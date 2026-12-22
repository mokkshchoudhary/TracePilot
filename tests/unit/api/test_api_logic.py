import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError

from tracepilot_api.errors import install_error_handlers
from tracepilot_api.schemas import TraceIn
from tracepilot_api.services.ingest import canonical_digest, validate_tree

ROOT = {
    "span_id": "aaaaaaaaaaaaaaaa",
    "parent_span_id": None,
    "name": "root",
    "kind": "internal",
    "started_at": "2026-01-01T12:00:00Z",
    "ended_at": "2026-01-01T12:00:00.450Z",
    "status": "ok",
}
CHILD = {
    "span_id": "bbbbbbbbbbbbbbbb",
    "parent_span_id": "aaaaaaaaaaaaaaaa",
    "name": "child",
    "kind": "tool",
    "started_at": "2026-01-01T12:00:00.010Z",
    "ended_at": "2026-01-01T12:00:00.060Z",
    "status": "ok",
}


def payload(spans=None):
    return TraceIn.model_validate({"trace_id": "1" * 32, "spans": spans or [ROOT, CHILD]})


@pytest.mark.parametrize(
    "change",
    [
        {"extra": 1},
        {"input_tokens": -1},
        {"input_tokens": 1.2},
        {"started_at": "2026-01-01T12:00:00"},
    ],
)
def test_schema_rejects_bad_fields(change):
    span = ROOT | change
    with pytest.raises(ValidationError):
        payload([span])


def test_negative_duration_rejected_by_tree():
    item = payload([ROOT | {"ended_at": "2026-01-01T11:59:59Z"}])
    with pytest.raises(Exception, match="end times"):
        validate_tree(item)


@pytest.mark.parametrize(
    "spans",
    [
        [ROOT, ROOT],
        [ROOT | {"parent_span_id": "bbbbbbbbbbbbbbbb"}, CHILD],
        [ROOT, CHILD | {"parent_span_id": "cccccccccccccccc"}],
    ],
)
def test_invalid_trees(spans):
    with pytest.raises(Exception):
        validate_tree(payload(spans))


def test_digest_order_and_timezone_stable():
    original = payload()
    alternate = payload([CHILD, ROOT])
    assert canonical_digest(original) == canonical_digest(alternate)
    shifted = [
        ROOT
        | {"started_at": "2026-01-01T13:00:00+01:00", "ended_at": "2026-01-01T13:00:00.450+01:00"},
        CHILD
        | {
            "started_at": "2026-01-01T13:00:00.010+01:00",
            "ended_at": "2026-01-01T13:00:00.060+01:00",
        },
    ]
    assert canonical_digest(payload(shifted)) == canonical_digest(original)


def test_validation_errors_never_echo_input_values():
    app = FastAPI()
    install_error_handlers(app)

    @app.post("/")
    def endpoint(value: int):
        return value

    response = TestClient(app).post("/?value=secret-value")
    assert response.status_code == 422
    assert "secret-value" not in response.text
    assert "input" not in response.text
