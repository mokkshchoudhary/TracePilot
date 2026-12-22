from datetime import UTC, datetime, timedelta


def _payload(identity, at, session, *, status="ok", environment="dev", counts=None):
    root = {
        "span_id": "a" * 16,
        "parent_span_id": None,
        "name": "root",
        "kind": "internal",
        "started_at": at.isoformat(),
        "ended_at": (at + timedelta(milliseconds=100)).isoformat(),
        "status": status,
    }
    child = {
        "span_id": "b" * 16,
        "parent_span_id": "a" * 16,
        "name": "call",
        "kind": "llm",
        "started_at": at.isoformat(),
        "ended_at": (at + timedelta(milliseconds=50)).isoformat(),
        "status": "ok",
    }
    if counts:
        child.update(counts)
    return {
        "trace_id": identity,
        "environment": environment,
        "session_id": session,
        "spans": [root, child],
    }


def test_session_aggregates_detail_order_paging_and_unlinked(client):
    c, key, _, _ = client
    at = datetime(2026, 4, 1, tzinfo=UTC)
    for p in [
        _payload("1" * 32, at, "aggregate", counts={"input_tokens": 3, "output_tokens": 5}),
        _payload(
            "2" * 32,
            at + timedelta(seconds=1),
            "aggregate",
            status="error",
            environment="prod",
            counts={"input_tokens": 7},
        ),
        _payload("3" * 32, at, "empty-session", counts=None),
        _payload("4" * 32, at + timedelta(seconds=3), None),
    ]:
        assert (
            c.post("/v1/traces", json=p, headers={"Authorization": f"Bearer {key}"}).status_code
            == 201
        )
    h = {"Authorization": f"Bearer {key}"}
    sessions = c.get("/v1/sessions", headers=h).json()["items"]
    aggregate = c.get("/v1/sessions/aggregate", headers=h).json()
    assert {
        k: aggregate[k]
        for k in (
            "trace_count",
            "error_count",
            "input_tokens",
            "output_tokens",
            "total_tokens",
            "environments",
        )
    } == {
        "trace_count": 2,
        "error_count": 1,
        "input_tokens": 10,
        "output_tokens": 5,
        "total_tokens": 15,
        "environments": ["dev", "prod"],
    }
    assert (
        aggregate["first_started_at"] < aggregate["last_ended_at"]
        and aggregate["duration_ms"] == 1100
    )
    assert sessions[0]["session_id"] == "aggregate"
    detail = aggregate["traces"]
    assert [x["trace_id"] for x in detail] == ["1" * 32, "2" * 32]
    empty = c.get("/v1/sessions/empty-session", headers=h).json()
    assert (
        empty["input_tokens"] is None
        and empty["output_tokens"] is None
        and empty["total_tokens"] is None
    )
    assert c.get("/v1/sessions/unknown", headers=h).status_code == 404
    assert all(x["session_id"] is not None for x in sessions)
    cursor = None
    page_ids = []
    while True:
        result = c.get(
            "/v1/sessions", params={"limit": 1, **({"cursor": cursor} if cursor else {})}, headers=h
        ).json()
        page_ids.extend(x["session_id"] for x in result["items"])
        cursor = result["next_cursor"]
        if cursor is None:
            break
    assert page_ids == [x["session_id"] for x in sessions]


def test_ingest_session_validation_and_m1_digest_compatibility(client):
    from tracepilot_api.schemas import TraceIn
    from tracepilot_api.services.ingest import canonical_digest

    c, key, project_id, factory = client
    base = _payload("5" * 32, datetime(2026, 4, 2, tzinfo=UTC), "unused")
    base.pop("session_id")
    expected = canonical_digest(TraceIn.model_validate(base))
    response = c.post("/v1/traces", json=base, headers={"Authorization": f"Bearer {key}"})
    assert response.status_code == 201
    with factory() as db:
        from tracepilot_api.models import Trace

        row = db.get(Trace, (project_id, "5" * 32))
        assert row.payload_digest == expected
    with_session = _payload("6" * 32, datetime(2026, 4, 2, tzinfo=UTC), "session-1")
    invalid = _payload("7" * 32, datetime(2026, 4, 2, tzinfo=UTC), "bad session!")
    assert (
        c.post("/v1/traces", json=invalid, headers={"Authorization": f"Bearer {key}"}).status_code
        == 422
    )
    assert (
        c.post(
            "/v1/traces", json=with_session, headers={"Authorization": f"Bearer {key}"}
        ).status_code
        == 201
    )
    with factory() as db:
        row = db.get(Trace, (project_id, "6" * 32))
        assert row.payload_digest != expected
