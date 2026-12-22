import json

from tracepilot_eval.cases import EvaluationCase, export_jsonl, import_jsonl


def case(external_id="synthetic-1"):
    return {
        "external_id": external_id,
        "task": "customer_support",
        "input": {"message": "synthetic"},
    }


def test_jsonl_round_trip_and_stable_order():
    rows, errors = import_jsonl(json.dumps(case()) + "\n")
    assert errors == []
    assert isinstance(rows[0], EvaluationCase)
    encoded = export_jsonl(rows)
    assert encoded == export_jsonl(rows)
    assert list(json.loads(encoded).keys()) == [
        "external_id",
        "task",
        "input",
        "tags",
        "expected_label",
        "metadata",
    ]


def test_jsonl_safe_row_errors_and_duplicate_ids():
    secret = "SYNTHETIC-ROW-CONTENT-MUST-NOT-ECHO"
    rows, errors = import_jsonl(
        json.dumps(case("dup")) + "\n" + json.dumps(case("dup")) + "\n" + secret
    )
    assert len(rows) == 1
    assert [(error.line, error.message) for error in errors] == [
        (2, "duplicate external_id"),
        (3, "invalid JSON row"),
    ]
    assert secret not in repr(errors)


def test_jsonl_size_bounds():
    cases, errors = import_jsonl(b"x" * (5 * 1024 * 1024 + 1))
    assert cases == [] and errors[0].line == 0
    oversized_row = json.dumps({**case(), "input": {"blob": "x" * (64 * 1024)}})
    _, errors = import_jsonl(oversized_row)
    assert errors[0].line == 1 and "64 KiB" in errors[0].message
    _, errors = import_jsonl(b"\xff")
    assert errors[0].message == "input must be UTF-8"
