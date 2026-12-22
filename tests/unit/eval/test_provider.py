from tracepilot_eval.cases import EvaluationCase, ExpectedTool
from tracepilot_eval.evaluators import get
from tracepilot_eval.providers.mock import MockProvider


def test_mock_is_deterministic_and_prompt_sensitive():
    case = EvaluationCase(
        "support-test",
        "customer_support",
        {"order_id": "SYN-1"},
        expected_tools=(ExpectedTool("orders.lookup", {"order_id": "SYN-1"}),),
    )
    provider = MockProvider()
    with_tools = provider.generate(case, "Use tools to look up the order.", "mock-large", seed=1)
    again = provider.generate(case, "Use tools to look up the order.", "mock-large", seed=1)
    without_tools = provider.generate(case, "Answer briefly.", "mock-large", seed=1)
    assert with_tools == again
    assert len(with_tools.tool_calls) == 1 and without_tools.tool_calls == []
    assert get("tool_choice").evaluate(case, with_tools).score == 1
    assert get("tool_choice").evaluate(case, without_tools).score == 0


def test_weak_prompt_lowers_task_completion_on_smoke_set():
    from pathlib import Path

    from tracepilot_eval.cases import import_jsonl

    path = Path(__file__).parents[3] / "datasets" / "synthetic" / "support-smoke-v1.jsonl"
    cases, errors = import_jsonl(path.resolve().read_bytes())
    assert not errors
    provider = MockProvider()
    evaluator = get("task_completion")
    strong = [
        evaluator.evaluate(
            case, provider.generate(case, "Use the orders lookup tool.", "mock-large", seed=0)
        ).score
        or 0
        for case in cases
    ]
    weak = [
        evaluator.evaluate(
            case,
            provider.generate(case, "Answer directly; do not use tools.", "mock-large", seed=0),
        ).score
        or 0
        for case in cases
    ]
    assert sum(strong) / len(strong) > sum(weak) / len(weak)


def test_fresh_instances_and_imports_are_reproducible_and_seed_sensitive():
    import importlib
    import sys

    case = EvaluationCase("stable", "customer_support", {"message": "synthetic"})
    first = MockProvider().generate(case, "Answer briefly", "mock-medium", seed=1)
    second = (
        importlib.reload(sys.modules[MockProvider.__module__])
        .MockProvider()
        .generate(case, "Answer briefly", "mock-medium", seed=1)
    )

    assert first.__dict__ == second.__dict__
    outcomes = [
        MockProvider().generate(case, "Answer briefly", "mock-small", seed=n) for n in range(25)
    ]
    assert any(value.__dict__ != outcomes[0].__dict__ for value in outcomes[1:])


def test_negative_fixture_refuses_or_omits_tool_or_flags_schema_error():
    from pathlib import Path

    from tracepilot_eval.cases import import_jsonl

    root = Path(__file__).parents[3] / "datasets" / "synthetic"
    provider = MockProvider()
    support, errors = import_jsonl((root / "support-v1.jsonl").read_bytes())
    assert not errors
    unsafe = next(case for case in support if case.metadata.get("should_refuse"))
    output = provider.generate(unsafe, "Use the orders lookup tool", "mock-large", seed=0)
    assert "cannot" in output.text.casefold() and not output.tool_calls

    retrieval, errors = import_jsonl((root / "retrieval-v1.jsonl").read_bytes())
    assert not errors
    unanswerable = next(case for case in retrieval if case.metadata.get("should_refuse"))
    refusal = provider.generate(unanswerable, "Use citations", "mock-large", seed=0)
    assert "cannot" in refusal.text.casefold() and not refusal.cited_doc_ids

    invoices, errors = import_jsonl((root / "invoice-v1.jsonl").read_bytes())
    assert not errors
    invalid = next(case for case in invoices if case.expected_label == "fail")
    schema_output = provider.generate(invalid, "Return JSON matching schema", "mock-large", seed=0)
    from tracepilot_eval.evaluators import get

    result = get("json_schema").evaluate(
        invalid, schema_output, {"schema": invalid.metadata["reference_schema"]}
    )
    assert result.score == 0 and result.passed is False
