from dataclasses import replace

from tracepilot_eval.cases import Document, EvaluationCase, ExpectedTool
from tracepilot_eval.evaluators import EvalResult, aggregate, get
from tracepilot_eval.evaluators import list as list_evaluators
from tracepilot_eval.providers._common import messages_for
from tracepilot_eval.providers.mock import CandidateOutput, CandidateToolCall


def fixtures(name):
    case = EvaluationCase(
        "eval-test",
        "customer_support",
        {"order_id": "SYN-1"},
        reference_answer={"id": "SYN-1"},
        expected_tools=(ExpectedTool("orders.lookup", {"order_id": "SYN-1"}),),
        documents=(Document("doc-1", "Synthetic evidence."),),
        metadata={"relevant_doc_ids": ["doc-1"]},
    )
    good = CandidateOutput(
        "synthetic evidence [doc-1]",
        [CandidateToolCall("orders.lookup", {"order_id": "SYN-1"})],
        ["doc-1"],
        {"id": "SYN-1"},
    )
    bad = CandidateOutput("", [CandidateToolCall("wrong", {})], ["unknown"], [])
    configs = {
        "json_schema": ({"schema": {"type": "object"}}, {"schema": {"type": "null"}}),
        "required_fields": ({"fields": ["id"]}, {"fields": ["missing"]}),
        "keyword": ({"keywords": ["synthetic"]}, {"keywords": ["absent"]}),
        "pattern": ({"pattern": "synthetic"}, {"pattern": "^absent$"}),
        "length": ({"min": 1, "max": 100}, {"min": 200, "max": 300}),
        "tool_choice": (
            {"expected_names": ["orders.lookup"]},
            {"expected_names": ["orders.lookup"]},
        ),
        "tool_arguments": ({"required_keys": ["order_id"]}, {"required_keys": ["absent"]}),
        "repeated_calls": ({"allowed_repeats": 0}, {"allowed_repeats": 0}),
        "task_completion": ({"k": 5}, {"k": 5}),
        "retrieval_precision_at_k": ({"k": 5}, {"k": 1}),
        "retrieval_recall_at_k": ({"k": 5}, {"k": 1}),
        "citation_validity": ({}, {}),
    }
    good_case = case
    if name == "task_completion":
        good_case = replace(case, task="customer_support", reference_answer=None)
    if name.startswith("retrieval_") or name == "citation_validity":
        good_case = replace(case, task="document_retrieval")
    if name == "repeated_calls":
        bad = replace(good, tool_calls=good.tool_calls * 3)
    return good_case, good, bad, configs[name]


def test_all_registered_evaluator_examples_execute_as_pass_and_fail():
    assert len(list_evaluators()) == 12
    for evaluator in list_evaluators():
        assert evaluator.version == "1" and evaluator.examples
        case, good, bad, (good_config, bad_config) = fixtures(evaluator.name)
        passed = evaluator.evaluate(case, good, good_config)
        failed = evaluator.evaluate(case, bad, bad_config)
        assert passed.score == 1 and passed.passed is True, evaluator.name
        assert failed.score == 0 and failed.passed is False, evaluator.name


def test_skipped_are_excluded_from_aggregate_denominators():
    results = [
        EvalResult(0.8, True, "ok"),
        EvalResult(None, None, "skip", True, "missing"),
        EvalResult(0.2, False, "bad"),
    ]
    result = aggregate(results)
    assert result.scored == 2 and result.skipped == 1
    assert result.mean == 0.5 and result.pass_rate == 0.5
    assert aggregate([results[1]]).mean is None


def test_catastrophic_pattern_is_skipped_with_bounded_timeout():
    case = EvaluationCase("pattern", "customer_support", {"x": 1})
    output = CandidateOutput("a" * 19_999 + "!", [])
    result = get("pattern").evaluate(
        case, output, {"pattern": "^(a|aa)+$", "timeout_seconds": 0.02}
    )
    assert result.skipped and result.skip_reason == "pattern_timeout"


def test_provider_messages_do_not_include_answer_key_or_expected_tools():
    case, _, _, _ = fixtures("required_fields")
    case = replace(
        case,
        reference_answer={"private_answer_key": "secret-answer"},
        expected_tools=(ExpectedTool("private.tool", {"secret_argument": "secret-tool"}),),
    )
    messages = messages_for(case, "answer safely")
    assert "secret-answer" not in messages[1]["content"]
    assert "secret-tool" not in messages[1]["content"]
    assert "reference_answer" not in messages[1]["content"]
    assert "expected_tools" not in messages[1]["content"]
    assert "documents" in messages[1]["content"]


def test_required_fields_scores_json_text_without_reference_fallback():
    case, _, _, _ = fixtures("required_fields")
    evaluator = get("required_fields")
    assert evaluator.evaluate(case, CandidateOutput("prose", []), {"fields": ["id"]}).score == 0
    assert (
        evaluator.evaluate(case, CandidateOutput('{"id":"SYN-1"}', []), {"fields": ["id"]}).score
        == 1
    )
