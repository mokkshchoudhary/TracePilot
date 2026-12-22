from datetime import UTC, datetime, timedelta

from tracepilot_api.models import ApiKey, Project
from tracepilot_api.security import issue_key


def _trace(
    identity,
    start,
    *,
    name="support.request",
    status="ok",
    environment="development",
    session=None,
    model=None,
    tokens=None,
    child="orders.lookup",
):
    spans = [
        {
            "span_id": "a" * 16,
            "parent_span_id": None,
            "name": name,
            "kind": "internal",
            "started_at": start.isoformat(),
            "ended_at": (start + timedelta(milliseconds=450)).isoformat(),
            "status": status,
        }
    ]
    if child:
        span = {
            "span_id": "b" * 16,
            "parent_span_id": "a" * 16,
            "name": child,
            "kind": "llm" if model else "tool",
            "started_at": start.isoformat(),
            "ended_at": (start + timedelta(milliseconds=80)).isoformat(),
            "status": "ok",
        }
        if model:
            span["model"] = model
        if tokens:
            span.update(tokens)
        spans.append(span)
    result = {"trace_id": identity, "environment": environment, "spans": spans}
    if session:
        result["session_id"] = session
    return result


def _ingest(client, key, payload):
    return client.post("/v1/traces", json=payload, headers={"Authorization": f"Bearer {key}"})


def test_trace_filters_and_summary_fields(client):
    c, key, _, _ = client
    anchor = datetime(2026, 2, 1, tzinfo=UTC)
    payloads = [
        _trace(
            "1" * 32,
            anchor,
            status="error",
            environment="staging",
            session="sess-a",
            model="Mock-X",
            tokens={"input_tokens": 4, "output_tokens": 6},
            name="Support.Root",
            child="Search.Child",
        ),
        _trace(
            "2" * 32,
            anchor + timedelta(days=1),
            environment="production",
            model="Mock-Y",
            child="plain.child",
        ),
        _trace("3" * 32, anchor - timedelta(days=1), child=None),
    ]
    for p in payloads:
        assert _ingest(c, key, p).status_code == 201
    h = {"Authorization": f"Bearer {key}"}

    def ids(**params):
        return [
            x["trace_id"] for x in c.get("/v1/traces", params=params, headers=h).json()["items"]
        ]

    assert ids(q="1" * 32) == ["1" * 32]
    assert ids(q="support.rOOt") == ["1" * 32]
    assert ids(q="SEARCH.CHILD") == ["1" * 32]
    assert ids(q="%") == [] and ids(q="_") == []
    assert ids(status="error") == ["1" * 32]
    assert ids(model="Mock-X") == ["1" * 32]
    assert ids(min_duration_ms=449) == ["2" * 32, "1" * 32, "3" * 32]
    assert ids(environment="production") == ["2" * 32]
    assert ids(session_id="sess-a") == ["1" * 32]
    assert ids(start_from=anchor.isoformat()) == ["2" * 32, "1" * 32]
    assert ids(start_to=anchor.isoformat()) == ["3" * 32]
    assert ids(status="error", environment="staging", session_id="sess-a") == ["1" * 32]
    item = c.get("/v1/traces", params={"q": "1" * 32}, headers=h).json()["items"][0]
    assert item["session_id"] == "sess-a" and item["total_tokens"] == 10
    no_counts = c.get("/v1/traces", params={"q": "2" * 32}, headers=h).json()["items"][0]
    assert no_counts["total_tokens"] is None


def test_cursor_tie_order_filter_binding_and_validation(client):
    c, key, _, _ = client
    start = datetime(2026, 3, 1, tzinfo=UTC)
    inserted = [f"{n:032x}" for n in range(1, 46)]
    for n, identity in enumerate(inserted):
        payload = _trace(
            identity,
            start if n < 30 else start - timedelta(seconds=n),
            environment="development" if n % 2 else "staging",
        )
        assert _ingest(c, key, payload).status_code == 201
    h = {"Authorization": f"Bearer {key}"}
    expected = sorted(
        inserted,
        key=lambda identity: (
            start
            if inserted.index(identity) < 30
            else start - timedelta(seconds=inserted.index(identity)),
            identity,
        ),
        reverse=True,
    )
    filtered_expected = sorted(
        [identity for identity in inserted if inserted.index(identity) % 2 == 1],
        key=lambda identity: (
            start
            if inserted.index(identity) < 30
            else start - timedelta(seconds=inserted.index(identity)),
            identity,
        ),
        reverse=True,
    )
    for params, want in [({}, expected), ({"environment": "development"}, filtered_expected)]:
        got, cursor = [], None
        while True:
            response = c.get(
                "/v1/traces",
                params={**params, "limit": 7, **({"cursor": cursor} if cursor else {})},
                headers=h,
            )
            assert response.status_code == 200
            page = response.json()
            got.extend(item["trace_id"] for item in page["items"])
            cursor = page["next_cursor"]
            if cursor is None:
                break
        assert got == want, (params, got, want)
        assert len(got) == len(set(got))
    first = c.get("/v1/traces", params={"limit": 7}, headers=h).json()
    cursor = first["next_cursor"]
    for params, expected_status in [
        ({"cursor": cursor, "status": "error"}, 400),
        ({"cursor": "garbage"}, 400),
        ({"start_from": "2026-01-01T00:00:00", "limit": 1}, 422),
        ({"limit": 0}, 422),
        ({"limit": 101}, 422),
    ]:
        response = c.get("/v1/traces", params=params, headers=h)
        assert response.status_code == expected_status
        if expected_status == 400:
            assert response.json()["error"]["code"] == "invalid_cursor"


def test_project_endpoint_and_new_endpoint_isolation(client):
    c, key_a, _, factory = client
    assert (
        _ingest(
            c, key_a, _trace("a" * 32, datetime.now(UTC), session="private", environment="only-a")
        ).status_code
        == 201
    )
    with factory.begin() as db:
        project = Project(
            name="project-b", organization_id=db.query(Project).first().organization_id
        )
        db.add(project)
        db.flush()
        key_b, digest = issue_key()
        db.add(ApiKey(project_id=project.id, key_digest=digest))
    h_a, h_b = ({"Authorization": f"Bearer {k}"} for k in (key_a, key_b))
    info = c.get("/v1/project", headers=h_a).json()
    assert (
        info["name"] == "integration"
        and info["is_demo"] is False
        and info["environments"] == ["only-a"]
    )
    assert c.get("/v1/project", headers=h_b).json()["environments"] == []
    assert c.get("/v1/traces", headers=h_b).json()["items"] == []
    assert c.get("/v1/sessions", headers=h_b).json()["items"] == []
    assert c.get("/v1/sessions/private", headers=h_b).status_code == 404
    assert c.get("/v1/sessions/private", headers=h_a).status_code == 200
