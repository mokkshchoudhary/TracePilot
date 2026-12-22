import json

import pytest

from tracepilot_api.errors import ApiError
from tracepilot_api.routes.datasets import _cursor_uuid, _validated
from tracepilot_eval.cases import EvaluationCase, export_jsonl, validate_case
from tracepilot_eval.evaluators import list as list_evaluators
from tracepilot_eval.judge import RUBRICS


def test_dataset_case_validation_rejects_untrusted_fields_without_echo():
    with pytest.raises(Exception) as error:
        _validated({"external_id": "secret-row", "task": "not-a-task", "input": {}})
    assert "secret-row" not in str(error.value)
    assert "task is unsupported" in str(error.value)


def test_case_from_trace_requires_explicit_sanitised_input():
    with pytest.raises(Exception, match="sanitised input"):
        _validated({"external_id": "case-1", "task": "customer_support"}, "1" * 32)
    case = _validated(
        {"external_id": "case-1", "task": "customer_support", "input": {"synthetic": True}},
        "A" * 32,
    )
    assert case.source_trace_id == "a" * 32


def test_export_roundtrip_has_stable_compact_line_format():
    value = {
        "external_id": "stable-1",
        "task": "invoice_extraction",
        "input": {"invoice": "synthetic"},
        "tags": ["test"],
    }
    case, errors = validate_case(value)
    assert not errors and case is not None
    encoded = export_jsonl([case])
    assert encoded.endswith("\n")
    assert json.loads(encoded) == case.to_dict()
    assert export_jsonl([case]) == encoded


@pytest.mark.parametrize("value", [None, [], {}, {"external_id": "ok", "task": "bad", "input": {}}])
def test_library_case_model_errors_stay_bounded(value):
    case, errors = validate_case(value)
    assert case is None
    assert errors
    assert all(len(message) < 100 for message in errors)


def test_registry_and_rubrics_are_versioned_and_descriptive():
    evaluators = list_evaluators()
    assert len(evaluators) >= 10
    assert all(item.name and item.version and item.examples for item in evaluators)
    assert {item.name for item in RUBRICS.values()} == {
        "relevance",
        "groundedness",
        "completeness",
        "instruction_following",
        "tone",
    }


def test_evaluation_case_roundtrip_keeps_expected_tool_content():
    case = _validated(
        {
            "external_id": "tool-1",
            "task": "customer_support",
            "input": {"synthetic": True},
            "expected_tools": [{"name": "lookup", "arguments": {"id": "fixture"}}],
            "tags": ["tool"],
        }
    )
    rebuilt, errors = validate_case(case.to_dict())
    assert not errors and isinstance(rebuilt, EvaluationCase)
    assert rebuilt.to_dict() == case.to_dict()


def test_dataset_cursor_identity_must_be_a_uuid():
    with pytest.raises(ApiError) as error:
        _cursor_uuid((None, "not-a-uuid"))
    assert error.value.status == 400
