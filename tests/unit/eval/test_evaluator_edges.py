from dataclasses import replace
from pathlib import Path

import pytest

from tracepilot_eval.cases import Document, EvaluationCase, ExpectedTool, import_jsonl
from tracepilot_eval.evaluators import aggregate, get
from tracepilot_eval.evaluators import list as list_evaluators
from tracepilot_eval.providers.mock import CandidateOutput, CandidateToolCall


@pytest.mark.parametrize("name", [item.name for item in list_evaluators()])
def test_missing_required_inputs_are_skipped_and_excluded(name):
    evaluator = get(name)
    result = evaluator.evaluate(
        EvaluationCase("missing", "customer_support", {}, documents=()),
        None,
        evaluator.examples[0][0],
    )
    assert result.skipped and result.skip_reason == "missing_required_input"
    summary = aggregate([result])
    assert summary.scored == 0 and summary.skipped == 1 and summary.mean is None


@pytest.mark.parametrize(
    "name,config,output",
    [
        ("keyword", {"keywords": ["x"], "threshold": 0.5}, CandidateOutput("x")),
        ("length", {"min": 2, "max": 4, "threshold": 0.8}, CandidateOutput("x")),
        ("task_completion", {"threshold": 0.9}, CandidateOutput("answer")),
    ],
)
def test_threshold_override_is_applied(name, config, output):
    case = EvaluationCase("threshold", "customer_support", {}, expected_tools=())
    assert get(name).evaluate(case, output, config).passed is (name != "length")


@pytest.mark.parametrize("name", [item.name for item in list_evaluators()])
def test_every_scored_result_is_bounded(name):
    case = EvaluationCase(
        "bounded",
        "customer_support",
        {},
        reference_answer="text",
        expected_tools=(),
        documents=(Document("d", "text"),),
        metadata={"relevant_doc_ids": ["d"]},
    )
    result = get(name).evaluate(case, CandidateOutput("text [d]", [], ["d"], {"x": 1}))
    if result.score is not None:
        assert 0 <= result.score <= 1


def test_json_schema_distinguishes_invalid_json_text_and_structured_dict():
    case = EvaluationCase("schema", "invoice_extraction", {})
    evaluator = get("json_schema")
    config = {"schema": {"type": "object", "required": ["id"]}}
    assert evaluator.evaluate(case, CandidateOutput("{oops"), config).score == 0
    assert evaluator.evaluate(case, CandidateOutput("", structured={"id": 3}), config).score == 1
    assert evaluator.evaluate(case, CandidateOutput("", structured={}), config).score == 0


def test_tool_arguments_partial_match_and_repeated_calls_at_limit():
    case = EvaluationCase(
        "tools",
        "customer_support",
        {},
        expected_tools=(
            ExpectedTool("lookup", {"id": "1", "region": "west"}),
            ExpectedTool("lookup", {"id": "2"}),
        ),
    )
    output = CandidateOutput(
        "",
        [
            CandidateToolCall("lookup", {"id": "1", "region": "wrong"}),
            CandidateToolCall("lookup", {"id": "2"}),
        ],
    )
    assert get("tool_arguments").evaluate(case, output, {"required_keys": ["id"]}).score == 1
    repeated_case = replace(case, expected_tools=())
    repeated = CandidateOutput("", [CandidateToolCall("lookup", {"id": "1"})] * 3)
    evaluator = get("repeated_calls")
    assert evaluator.evaluate(repeated_case, repeated, {"allowed_repeats": 2}).score == 1
    assert evaluator.evaluate(
        repeated_case, repeated, {"allowed_repeats": 1}
    ).score == pytest.approx(0.5)


@pytest.mark.parametrize("name", ["retrieval_precision_at_k", "retrieval_recall_at_k"])
def test_retrieval_k_larger_than_results_and_no_relevant_docs(name):
    case = EvaluationCase(
        "retrieval",
        "document_retrieval",
        {},
        documents=(Document("d1", "x"),),
        metadata={"relevant_doc_ids": ["d1", "d2"]},
    )
    result = get(name).evaluate(case, CandidateOutput("", cited_doc_ids=["d1"]), {"k": 10})
    assert result.score == (1.0 if name.endswith("precision_at_k") else 0.5)
    empty = replace(case, metadata={"relevant_doc_ids": []})
    skipped = get(name).evaluate(empty, CandidateOutput("", cited_doc_ids=[]))
    assert skipped.skipped and skipped.skip_reason == "missing_relevant_docs"


def test_citation_unknown_document_is_invalid():
    case = EvaluationCase("cite", "document_retrieval", {}, documents=(Document("known", "text"),))
    result = get("citation_validity").evaluate(
        case, CandidateOutput("[missing]", cited_doc_ids=["missing"])
    )
    assert result.score == 0 and result.passed is False


@pytest.mark.parametrize(
    "task,filename,good_i,bad_i",
    [
        ("customer_support", "support-v1.jsonl", 1, 0),
        ("document_retrieval", "retrieval-v1.jsonl", 1, 0),
        ("invoice_extraction", "invoice-v1.jsonl", 1, 0),
    ],
)
def test_task_completion_passes_and_fails_synthetic_cases(task, filename, good_i, bad_i):
    path = Path(__file__).parents[3] / "datasets" / "synthetic" / filename
    cases, errors = import_jsonl(path.read_bytes())
    assert not errors and cases[good_i].task == task and cases[bad_i].expected_label == "fail"
    # Use the case oracle directly to construct its expected successful output.
    good, bad = cases[good_i], cases[bad_i]
    if task == "customer_support":
        positive = CandidateOutput(
            "answer", [CandidateToolCall(t.name, t.arguments) for t in good.expected_tools or ()]
        )
        negative = CandidateOutput("answer", [CandidateToolCall("wrong", {})])
    elif task == "document_retrieval":
        ids = list(good.metadata["relevant_doc_ids"])
        positive = CandidateOutput(f"answer [{' '.join(ids)}]", cited_doc_ids=ids)
        negative = CandidateOutput("I cannot answer.", cited_doc_ids=[])
    else:
        positive = CandidateOutput("", structured=good.reference_answer)
        negative = CandidateOutput("", structured={})
    evaluator = get("task_completion")
    assert evaluator.evaluate(good, positive).score == 1
    if task == "document_retrieval" and bad.metadata.get("should_refuse"):
        assert evaluator.evaluate(bad, negative).passed is True
    else:
        assert evaluator.evaluate(bad, negative).passed is False
