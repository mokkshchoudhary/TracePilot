import json
import re
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stdout
from datetime import UTC, datetime
from io import StringIO

import httpx
from sqlalchemy import func, select

from tracepilot_api.models import Span, Trace

BODY = {
    "trace_id": "1" * 32,
    "spans": [
        {
            "span_id": "a" * 16,
            "parent_span_id": None,
            "name": "root",
            "kind": "internal",
            "started_at": "2026-01-01T12:00:00Z",
            "ended_at": "2026-01-01T12:00:00.450Z",
            "status": "ok",
        },
        {
            "span_id": "b" * 16,
            "parent_span_id": "a" * 16,
            "name": "lookup",
            "kind": "tool",
            "started_at": "2026-01-01T12:00:00.010Z",
            "ended_at": "2026-01-01T12:00:00.060Z",
            "status": "ok",
        },
    ],
}


def test_ingest_reads_idempotency_and_auth(client):
    c, key, _, factory = client
    headers = {"Authorization": "Bearer " + key}
    assert c.post("/v1/traces", json=BODY, headers=headers).status_code == 201
    assert c.post("/v1/traces", json=BODY, headers=headers).status_code == 200
    changed = json.loads(json.dumps(BODY))
    changed["environment"] = "prod"
    assert c.post("/v1/traces", json=changed, headers=headers).status_code == 409
    assert c.get("/v1/traces", headers=headers).json()["items"][0]["span_count"] == 2
    assert (
        c.get("/v1/traces/" + BODY["trace_id"], headers=headers).json()["spans"][0]["duration_ms"]
        == 450.0
    )
    assert c.get("/v1/traces").status_code == 401
    with factory() as db:
        assert db.scalar(select(func.count()).select_from(Trace)) == 1
        assert db.scalar(select(func.count()).select_from(Span)) == 2


def test_invalid_payloads_do_not_write(client):
    c, key, _, factory = client
    headers = {"Authorization": "Bearer " + key}
    cases = []
    for mutate in [
        lambda x: x["spans"][1].update(parent_span_id="c" * 16),
        lambda x: x["spans"][0].update(ended_at="2025-01-01T00:00:00Z"),
        lambda x: x["spans"][0].update(input_tokens=-1),
        lambda x: x.update(unexpected="value"),
    ]:
        data = json.loads(json.dumps(BODY))
        mutate(data)
        cases.append(data)
    for data in cases:
        assert c.post("/v1/traces", json=data, headers=headers).status_code == 422
    assert c.post("/v1/traces", content=b" " * 262145, headers=headers).status_code == 413
    with factory() as db:
        assert db.scalar(select(func.count()).select_from(Trace)) == 0


def test_project_isolation_and_revocation(client):
    c, key_a, project_a, factory = client
    assert (
        c.post("/v1/traces", json=BODY, headers={"Authorization": f"Bearer {key_a}"}).status_code
        == 201
    )
    with factory.begin() as db:
        from tracepilot_api.models import ApiKey, Project
        from tracepilot_api.security import issue_key

        project_b = Project(name="other", organization_id=db.query(Project).first().organization_id)
        db.add(project_b)
        db.flush()
        key_b, digest = issue_key()
        row = ApiKey(project_id=project_b.id, key_digest=digest)
        db.add(row)
        db.flush()
        key_id = row.id
    h = {"Authorization": f"Bearer {key_b}"}
    assert c.get("/v1/traces", headers=h).json()["items"] == []
    assert c.get("/v1/traces/" + BODY["trace_id"], headers=h).status_code == 404
    with factory.begin() as db:
        db.get(ApiKey, key_id).revoked_at = datetime.now(UTC)
    assert c.get("/v1/traces", headers=h).status_code == 401
    assert c.post("/v1/traces", json=BODY, headers=h).status_code == 401


def test_concurrent_identical_submissions(client):
    c, key, _, _ = client
    headers = {"Authorization": f"Bearer {key}"}

    def send(_):
        return c.post("/v1/traces", json=BODY, headers=headers).status_code

    with ThreadPoolExecutor(max_workers=8) as pool:
        codes = list(pool.map(send, range(8)))
    assert codes.count(201) == 1 and codes.count(200) == 7


def test_live_server_concurrency_and_project_scope(live_server, client):
    url, key, factory = live_server

    def send(body, token=key):
        with httpx.Client() as c:
            return c.post(
                url + "/v1/traces", json=body, headers={"Authorization": f"Bearer {token}"}
            ).status_code

    with ThreadPoolExecutor(max_workers=8) as pool:
        codes = list(pool.map(lambda _: send(BODY), range(8)))
    assert codes.count(201) == 1 and codes.count(200) == 7
    changed = json.loads(json.dumps(BODY))
    changed["environment"] = "changed"
    with ThreadPoolExecutor(max_workers=8) as pool:
        assert list(pool.map(lambda _: send(changed), range(8))) == [409] * 8
    with factory() as db:
        assert db.scalar(select(func.count()).select_from(Trace)) == 1
        assert db.scalar(select(func.count()).select_from(Span)) == 2

    _, key_a, _, factory = client
    with factory.begin() as db:
        from tracepilot_api.models import ApiKey, Project
        from tracepilot_api.security import issue_key

        project = Project(name="second", organization_id=db.query(Project).first().organization_id)
        db.add(project)
        db.flush()
        key_b, digest = issue_key()
        db.add(ApiKey(project_id=project.id, key_digest=digest))
    isolated = json.loads(json.dumps(BODY))
    isolated["trace_id"] = "2" * 32
    assert send(isolated, key_a) == 201
    assert send(isolated, key_b) == 201
    with httpx.Client() as c:
        list_a = c.get(url + "/v1/traces", headers={"Authorization": f"Bearer {key_a}"}).json()[
            "items"
        ]
        list_b = c.get(url + "/v1/traces", headers={"Authorization": f"Bearer {key_b}"}).json()[
            "items"
        ]
        assert {item["trace_id"] for item in list_a} == {BODY["trace_id"], isolated["trace_id"]}
        assert [item["trace_id"] for item in list_b] == [isolated["trace_id"]]
        for token in (key_a, key_b):
            h = {"Authorization": f"Bearer {token}"}
            assert c.get(url + "/v1/traces/" + isolated["trace_id"], headers=h).status_code == 200


def test_live_server_rejects_chunked_body_before_full_buffer(live_server):
    url, key, _ = live_server

    def chunks():
        yield b" " * 100_000
        yield b" " * 100_000
        yield b" " * 100_000

    with httpx.Client() as client:
        response = client.post(
            url + "/v1/traces",
            content=chunks(),
            headers={"Authorization": f"Bearer {key}"},
        )
    assert response.status_code == 413
    assert response.json()["error"]["code"] == "payload_too_large"


def test_health(client):
    c, *_ = client
    assert c.get("/health/live").status_code == 200
    assert c.get("/health/ready").status_code == 200


def test_admin_key_lifecycle(client, monkeypatch):
    c, _, _, factory = client
    import tracepilot_api.admin as admin

    monkeypatch.setattr(admin, "make_session_factory", lambda: factory)
    output = StringIO()
    with redirect_stdout(output):
        assert admin.main(["create-project", "--name", "admin-test"]) == 0
    created = output.getvalue()
    raw = re.search(r"project_key: (\S+)", created).group(1)
    assert created.count(raw) == 1
    project_id = re.search(r"project_id: ([\w-]+)", created).group(1)
    with factory() as db:
        from tracepilot_api.models import ApiKey

        rows = list(db.scalars(select(ApiKey)))
        row = next(item for item in rows if item.project_id.hex == project_id.replace("-", ""))
        assert re.fullmatch(r"[0-9a-f]{64}", row.key_digest)
        assert raw not in row.key_digest
        key_id = str(row.id)
    output = StringIO()
    with redirect_stdout(output):
        admin.main(["list-keys", "--project-id", project_id])
    assert raw not in output.getvalue()
    with redirect_stdout(StringIO()):
        admin.main(["revoke-key", "--key-id", key_id])
    assert (
        c.post("/v1/traces", json=BODY, headers={"Authorization": f"Bearer {raw}"}).status_code
        == 401
    )
