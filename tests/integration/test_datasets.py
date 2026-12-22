import json
import secrets
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError

from tracepilot_api.datasets import DATA_DIR, load_synthetic
from tracepilot_api.models import (
    ApiKey,
    AuditEvent,
    AuthSession,
    DatasetCase,
    DatasetSnapshot,
    Membership,
    Organization,
    Project,
    User,
)
from tracepilot_api.schemas import TraceIn
from tracepilot_api.security import digest, issue_key
from tracepilot_api.services.ingest import ingest


def _headers(key):
    return {"Authorization": f"Bearer {key}"}


def _mutation_headers(c, key):
    return getattr(c, "_dataset_mutation_headers", _headers(key))


def _set_admin(c, factory, project_id):
    with factory() as db:
        project = db.get(Project, project_id)
        user = User(
            email=f"{uuid.uuid4().hex}@example.test",
            display_name="Dataset admin",
            password_hash="unused",
        )
        db.add(user)
        db.flush()
        db.add(Membership(organization_id=project.organization_id, user_id=user.id, role="owner"))
        db.flush()
        token, csrf = secrets.token_urlsafe(24), secrets.token_urlsafe(24)
        now = datetime.now(UTC)
        db.add(
            AuthSession(
                user_id=user.id,
                token_digest=digest(token),
                csrf_digest=digest(csrf),
                expires_at=now + timedelta(hours=1),
                absolute_expires_at=now + timedelta(days=1),
            )
        )
        db.commit()
    c.cookies.set("tp_session", token)
    c._dataset_mutation_headers = {
        "X-TracePilot-Project": str(project_id),
        "X-CSRF-Token": csrf,
    }


def _case(external_id="case-1", **overrides):
    value = {
        "external_id": external_id,
        "task": "customer_support",
        "input": {"question": "synthetic question"},
        "reference_answer": "synthetic answer",
        "expected_tools": [{"name": "lookup", "arguments": {"order_id": "synthetic-1"}}],
        "documents": [{"id": "doc-1", "text": "synthetic text"}],
        "tags": ["smoke", "orders"],
        "expected_label": "pass",
        "metadata": {"source": "fixture"},
    }
    return value | overrides


def _jsonl(*cases):
    return "".join(
        json.dumps(case, ensure_ascii=False, separators=(",", ":")) + "\n" for case in cases
    )


def _new_dataset(c, key, name="support-v1"):
    response = c.post("/v1/datasets", json={"name": name}, headers=_mutation_headers(c, key))
    assert response.status_code == 201, response.text
    return response.json()["id"]


def _trace(db, project_id, trace_id="1" * 32):
    payload = TraceIn.model_validate(
        {
            "trace_id": trace_id,
            "environment": "test",
            "session_id": "opaque-session-1",
            "spans": [
                {
                    "span_id": "a" * 16,
                    "parent_span_id": None,
                    "name": "root.operation",
                    "kind": "internal",
                    "started_at": "2026-01-01T00:00:00Z",
                    "ended_at": "2026-01-01T00:00:01Z",
                    "status": "error",
                    "error_type": "TimeoutError",
                },
                {
                    "span_id": "b" * 16,
                    "parent_span_id": "a" * 16,
                    "name": "orders.lookup",
                    "kind": "tool",
                    "started_at": "2026-01-01T00:00:00.1Z",
                    "ended_at": "2026-01-01T00:00:00.8Z",
                    "status": "error",
                    "error_type": "TimeoutError",
                    "model": "mock-safe-model",
                },
            ],
        }
    )
    ingest(db, project_id, payload)


def _account(factory, role="owner"):
    with factory.begin() as db:
        org = Organization(name="dataset-org")
        user = User(
            email=f"{uuid.uuid4().hex}@example.test",
            display_name="Dataset test",
            password_hash="unused",
        )
        db.add_all([org, user])
        db.flush()
        db.add(Membership(organization_id=org.id, user_id=user.id, role=role))
        project = Project(name="dataset project", organization_id=org.id)
        db.add(project)
        db.flush()
        return user.id, project.id


def _session(c, factory, role="owner"):
    user_id, project_id = _account(factory, role)
    token, csrf = secrets.token_urlsafe(24), secrets.token_urlsafe(24)
    with factory.begin() as db:
        db.add(
            AuthSession(
                user_id=user_id,
                token_digest=digest(token),
                csrf_digest=digest(csrf),
                expires_at=datetime.now(UTC) + timedelta(hours=1),
                absolute_expires_at=datetime.now(UTC) + timedelta(days=1),
            )
        )
    c.cookies.set("tp_session", token)
    return {"X-TracePilot-Project": str(project_id), "X-CSRF-Token": csrf}, project_id


def test_dataset_crud_and_case_validation_errors(client):
    c, key, project_id, factory = client
    _set_admin(c, factory, project_id)
    created = c.post(
        "/v1/datasets", json={"name": "Support.v1", "bad": True}, headers=_mutation_headers(c, key)
    )
    assert created.status_code == 422
    created = c.post(
        "/v1/datasets",
        json={"name": "support-v1", "description": "synthetic"},
        headers=_mutation_headers(c, key),
    )
    assert created.status_code == 201
    dataset_id = created.json()["id"]
    assert (
        c.post(
            "/v1/datasets", json={"name": "support-v1"}, headers=_mutation_headers(c, key)
        ).status_code
        == 409
    )
    invalids = [
        _case(input="not-object"),
        _case(task="unsupported"),
        _case(expected_label="maybe"),
        _case(unknown="secret-row"),
        _case(input={"big": "x" * 65540}),
    ]
    for value in invalids:
        response = c.post(
            f"/v1/datasets/{dataset_id}/cases", json=value, headers=_mutation_headers(c, key)
        )
        assert response.status_code == 422
        assert "secret-row" not in response.text
    case = c.post(
        f"/v1/datasets/{dataset_id}/cases", json=_case(), headers=_mutation_headers(c, key)
    )
    assert case.status_code == 201
    case_id = case.json()["id"]
    assert (
        c.get(
            f"/v1/datasets/{dataset_id}/cases/{case_id}", headers=_mutation_headers(c, key)
        ).status_code
        == 200
    )
    changed = c.put(
        f"/v1/datasets/{dataset_id}/cases/{case_id}",
        json=_case("case-2"),
        headers=_mutation_headers(c, key),
    )
    assert changed.status_code == 200 and changed.json()["external_id"] == "case-2"
    assert (
        c.delete(
            f"/v1/datasets/{dataset_id}/cases/{case_id}", headers=_mutation_headers(c, key)
        ).status_code
        == 204
    )
    assert (
        c.get(
            f"/v1/datasets/{dataset_id}/cases/{case_id}", headers=_mutation_headers(c, key)
        ).status_code
        == 404
    )
    assert (
        c.patch(
            f"/v1/datasets/{dataset_id}",
            json={"name": None},
            headers=_mutation_headers(c, key),
        ).status_code
        == 422
    )
    assert (
        c.patch(
            f"/v1/datasets/{dataset_id}",
            json={"name": "updated"},
            headers=_mutation_headers(c, key),
        ).status_code
        == 200
    )
    assert (
        c.delete(f"/v1/datasets/{dataset_id}", headers=_mutation_headers(c, key)).status_code == 204
    )
    assert c.get(f"/v1/datasets/{dataset_id}", headers=_mutation_headers(c, key)).status_code == 200
    assert c.get("/v1/datasets", headers=_mutation_headers(c, key)).json()["items"] == []
    with factory() as db:
        archived = db.scalar(
            select(func.count())
            .select_from(AuditEvent)
            .where(
                AuditEvent.action == "dataset.archived",
                AuditEvent.target_id == dataset_id,
            )
        )
    assert archived == 1


def test_case_listing_filters_and_cursor(client):
    c, key, project_id, factory = client
    _set_admin(c, factory, project_id)
    dataset_id = _new_dataset(c, key)
    for n in range(3):
        response = c.post(
            f"/v1/datasets/{dataset_id}/cases",
            json=_case(
                f"case-{n}",
                tags=["smoke"] if n != 1 else ["other"],
                expected_label="fail" if n == 2 else "pass",
            ),
            headers=_mutation_headers(c, key),
        )
        assert response.status_code == 201
    filtered = c.get(
        f"/v1/datasets/{dataset_id}/cases?tag=smoke&task=customer_support&label=pass&q=case-0",
        headers=_mutation_headers(c, key),
    )
    assert [row["external_id"] for row in filtered.json()["items"]] == ["case-0"]
    first = c.get(
        f"/v1/datasets/{dataset_id}/cases?limit=1", headers=_mutation_headers(c, key)
    ).json()
    second = c.get(
        f"/v1/datasets/{dataset_id}/cases?limit=1&cursor={first['next_cursor']}",
        headers=_mutation_headers(c, key),
    ).json()
    assert first["items"][0]["id"] != second["items"][0]["id"]
    assert (
        c.get(
            f"/v1/datasets/{dataset_id}/cases?tag=smoke&cursor={first['next_cursor']}",
            headers=_mutation_headers(c, key),
        ).status_code
        == 400
    )


def test_import_happy_path_row_errors_and_safe_messages(client):
    c, key, project_id, factory = client
    _set_admin(c, factory, project_id)
    dataset_id = _new_dataset(c, key)
    payload = _jsonl(
        _case("one"), {"external_id": "private-row-value", "task": "nope", "input": {}}
    )
    response = c.post(
        f"/v1/datasets/{dataset_id}/import",
        params={"atomic": "false"},
        content=payload,
        headers=_mutation_headers(c, key) | {"Content-Type": "application/x-ndjson"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["imported"] == 1
    row_error = response.json()["row_errors"][0]
    assert row_error["line"] == 2 and row_error["code"] == "invalid_case"
    assert "private-row-value" not in response.text
    atomic_id = _new_dataset(c, key, "atomic")
    atomic = c.post(
        f"/v1/datasets/{atomic_id}/import",
        content=payload,
        headers=_mutation_headers(c, key) | {"Content-Type": "application/x-ndjson"},
    )
    assert atomic.json()["imported"] == 0
    assert (
        c.get(f"/v1/datasets/{atomic_id}", headers=_mutation_headers(c, key)).json()["case_count"]
        == 0
    )


@pytest.mark.parametrize(
    "mode,expected_imported,expected_skipped,expected_replaced,expected_error",
    [("skip", 1, 1, 0, 0), ("replace", 1, 0, 1, 0), ("error", 0, 0, 0, 1)],
)
def test_import_conflict_modes(
    client, mode, expected_imported, expected_skipped, expected_replaced, expected_error
):
    c, key, project_id, factory = client
    _set_admin(c, factory, project_id)
    dataset_id = _new_dataset(c, key)
    assert (
        c.post(
            f"/v1/datasets/{dataset_id}/cases",
            json=_case("same"),
            headers=_mutation_headers(c, key),
        ).status_code
        == 201
    )
    response = c.post(
        f"/v1/datasets/{dataset_id}/import?on_conflict={mode}",
        content=_jsonl(_case("same", input={"v": 2}), _case("new")),
        headers=_mutation_headers(c, key) | {"Content-Type": "application/x-ndjson"},
    )
    assert response.status_code == 200
    assert response.json()["imported"] == expected_imported
    assert response.json()["skipped"] == expected_skipped
    assert response.json()["replaced"] == expected_replaced
    assert len(response.json()["row_errors"]) == expected_error
    if mode == "replace":
        cases = c.get(
            f"/v1/datasets/{dataset_id}/cases?q=same", headers=_mutation_headers(c, key)
        ).json()["items"]
        assert cases[0]["input"] == {"v": 2}


def test_import_atomic_vs_non_atomic_source_trace_and_capacity(client):
    c, key, project_id, factory = client
    _set_admin(c, factory, project_id)
    dataset_id = _new_dataset(c, key)
    data = _jsonl(_case("valid"), _case("invalid", source_trace_id="f" * 32))
    atomic = c.post(
        f"/v1/datasets/{dataset_id}/import",
        content=data,
        headers=_mutation_headers(c, key) | {"Content-Type": "application/x-ndjson"},
    )
    assert atomic.status_code == 200 and atomic.json()["imported"] == 0
    partial = c.post(
        f"/v1/datasets/{dataset_id}/import?atomic=false",
        content=data,
        headers=_mutation_headers(c, key) | {"Content-Type": "application/x-ndjson"},
    )
    assert partial.status_code == 200 and partial.json()["imported"] == 1
    assert any(error["code"] == "source_trace_not_found" for error in partial.json()["row_errors"])
    _too_many = "\n".join(json.dumps(_case(f"bulk-{n}")) for n in range(10_001))
    response = c.post(
        f"/v1/datasets/{dataset_id}/import",
        content=_too_many,
        headers=_mutation_headers(c, key) | {"Content-Type": "application/x-ndjson"},
    )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "invalid_import"
    assert project_id
    assert factory


def test_oversized_import_body_is_413(client):
    c, key, project_id, factory = client
    _set_admin(c, factory, project_id)
    dataset_id = _new_dataset(c, key)
    response = c.post(
        f"/v1/datasets/{dataset_id}/import",
        content=b" " * (5 * 1024 * 1024 + 1),
        headers=_mutation_headers(c, key) | {"Content-Type": "application/x-ndjson"},
    )
    assert response.status_code == 413
    assert response.json()["error"]["code"] == "payload_too_large"


def test_export_round_trip_is_byte_stable(client):
    c, key, project_id, factory = client
    _set_admin(c, factory, project_id)
    dataset_id = _new_dataset(c, key)
    original = _jsonl(_case("a"), _case("b", reference_answer=None))
    imported = c.post(
        f"/v1/datasets/{dataset_id}/import",
        content=original,
        headers=_mutation_headers(c, key) | {"Content-Type": "application/x-ndjson"},
    )
    assert imported.json()["imported"] == 2
    exported = c.get(f"/v1/datasets/{dataset_id}/export", headers=_mutation_headers(c, key))
    dataset2 = _new_dataset(c, key, "roundtrip")
    result = c.post(
        f"/v1/datasets/{dataset2}/import",
        content=exported.content,
        headers=_mutation_headers(c, key) | {"Content-Type": "application/x-ndjson"},
    )
    assert result.status_code == 200
    assert (
        c.get(f"/v1/datasets/{dataset2}/export", headers=_mutation_headers(c, key)).content
        == exported.content
    )


def test_snapshots_are_immutable_and_versioned(client):
    c, key, _, factory = client
    _set_admin(c, factory, client[2])
    dataset_id = _new_dataset(c, key)
    created = c.post(
        f"/v1/datasets/{dataset_id}/cases", json=_case(), headers=_mutation_headers(c, key)
    ).json()
    first = c.post(
        f"/v1/datasets/{dataset_id}/snapshots",
        json={"note": "initial"},
        headers=_mutation_headers(c, key),
    ).json()
    original_digest = first["content_digest"]
    updated = c.put(
        f"/v1/datasets/{dataset_id}/cases/{created['id']}",
        json=_case("case-updated"),
        headers=_mutation_headers(c, key),
    )
    assert updated.status_code == 200
    assert (
        c.delete(
            f"/v1/datasets/{dataset_id}/cases/{created['id']}", headers=_mutation_headers(c, key)
        ).status_code
        == 204
    )
    snap_cases = c.get(
        f"/v1/snapshots/{first['id']}/cases", headers=_mutation_headers(c, key)
    ).json()["items"]
    assert snap_cases[0]["external_id"] == "case-1"
    assert (
        c.get(f"/v1/snapshots/{first['id']}", headers=_mutation_headers(c, key)).json()[
            "content_digest"
        ]
        == original_digest
    )
    with factory() as db, pytest.raises(DBAPIError):
        db.execute(
            text("UPDATE snapshot_cases SET external_id='changed' WHERE snapshot_id=:id"),
            {"id": first["id"]},
        )
        db.commit()
    with factory() as db, pytest.raises(DBAPIError):
        db.execute(
            text("UPDATE dataset_snapshots SET case_count=0 WHERE id=:id"), {"id": first["id"]}
        )
        db.commit()
    with factory() as db, pytest.raises(DBAPIError):
        db.execute(text("DELETE FROM snapshot_cases WHERE snapshot_id=:id"), {"id": first["id"]})
        db.commit()
    second = c.post(
        f"/v1/datasets/{dataset_id}/snapshots", json={}, headers=_mutation_headers(c, key)
    ).json()
    assert second["version"] == first["version"] + 1
    assert (
        c.get(f"/v1/snapshots/{first['id']}/export", headers=_mutation_headers(c, key)).status_code
        == 200
    )


def test_trace_case_template_source_requirements_and_isolation(client):
    c, key, project_id, factory = client
    _set_admin(c, factory, project_id)
    with factory.begin() as db:
        _trace(db, project_id)
    dataset_id = _new_dataset(c, key)
    template = c.get(f"/v1/traces/{'1' * 32}/case-template", headers=_mutation_headers(c, key))
    assert template.status_code == 200
    assert template.json()["trace"]["spans"] == [
        {
            "name": "root.operation",
            "kind": "internal",
            "status": "error",
            "error_type": "TimeoutError",
            "model": None,
        },
        {
            "name": "orders.lookup",
            "kind": "tool",
            "status": "error",
            "error_type": "TimeoutError",
            "model": "mock-safe-model",
        },
    ]
    assert "question" not in template.text and "input" in template.text
    incomplete = c.post(
        f"/v1/datasets/{dataset_id}/cases",
        json={"external_id": "derived", "task": "customer_support", "source_trace_id": "1" * 32},
        headers=_mutation_headers(c, key),
    )
    assert incomplete.status_code == 422
    wrong_trace = c.post(
        f"/v1/datasets/{dataset_id}/cases",
        json=_case("wrong", source_trace_id="2" * 32),
        headers=_mutation_headers(c, key),
    )
    assert wrong_trace.status_code == 404
    explicit = c.post(
        f"/v1/datasets/{dataset_id}/cases",
        json=_case("derived", source_trace_id="1" * 32),
        headers=_mutation_headers(c, key),
    )
    assert explicit.status_code == 201
    with factory() as db:
        audit = db.scalar(
            select(func.count())
            .select_from(AuditEvent)
            .where(text("action='dataset.case_from_trace'"))
        )
        assert audit == 1


def test_isolation_roles_and_key_scopes_for_all_dataset_surfaces(client):
    c, key, project_id, factory = client
    _set_admin(c, factory, project_id)
    dataset_id = _new_dataset(c, key)
    c.post(f"/v1/datasets/{dataset_id}/cases", json=_case(), headers=_mutation_headers(c, key))
    snapshot = c.post(
        f"/v1/datasets/{dataset_id}/snapshots", json={}, headers=_mutation_headers(c, key)
    ).json()
    org_id, other_id = _account(factory)
    other_dataset = uuid.uuid4()
    other_key, _ = issue_key()
    with factory.begin() as db:
        db.add(ApiKey(project_id=other_id, key_digest=digest(other_key), scopes=["traces:read"]))
    h = _headers(other_key)
    assert c.get(f"/v1/datasets/{dataset_id}", headers=h).status_code == 404
    assert c.get(f"/v1/datasets/{dataset_id}/cases", headers=h).status_code == 404
    assert c.get(f"/v1/snapshots/{snapshot['id']}", headers=h).status_code == 404
    assert c.get(f"/v1/snapshots/{snapshot['id']}/cases", headers=h).status_code == 404
    assert c.get(f"/v1/snapshots/{snapshot['id']}/export", headers=h).status_code == 404
    headers, viewer_project = _session(c, factory, "viewer")
    assert viewer_project != project_id
    assert c.get("/v1/datasets", headers=headers).status_code == 200
    assert c.post("/v1/datasets", json={"name": "blocked"}, headers=headers).status_code == 403
    read_key, _ = issue_key()
    with factory.begin() as db:
        db.add(
            ApiKey(project_id=project_id, key_digest=digest(read_key), scopes=["evaluations:run"])
        )
    assert c.get(f"/v1/snapshots/{snapshot['id']}", headers=_headers(read_key)).status_code == 200
    write_key, _ = issue_key()
    with factory.begin() as db:
        db.add(ApiKey(project_id=project_id, key_digest=digest(write_key), scopes=["traces:write"]))
    assert c.get("/v1/datasets", headers=_headers(write_key)).status_code == 403
    assert (
        c.post("/v1/datasets", json={"name": "nope"}, headers=_headers(write_key)).status_code
        == 403
    )
    assert org_id and other_dataset


def test_project_isolation_for_every_dataset_endpoint(client):
    c, key, project_a, factory = client
    _set_admin(c, factory, project_a)
    dataset_id = _new_dataset(c, key)
    case = c.post(
        f"/v1/datasets/{dataset_id}/cases",
        json=_case(),
        headers=_mutation_headers(c, key),
    ).json()
    snapshot = c.post(
        f"/v1/datasets/{dataset_id}/snapshots",
        json={},
        headers=_mutation_headers(c, key),
    ).json()
    _, project_b = _account(factory)
    _set_admin(c, factory, project_b)
    headers = c._dataset_mutation_headers
    assert c.get("/v1/datasets", headers=headers).json()["items"] == []
    assert c.post("/v1/datasets", json={"name": "isolated"}, headers=headers).status_code == 201
    calls = [
        c.get(f"/v1/datasets/{dataset_id}", headers=headers),
        c.patch(f"/v1/datasets/{dataset_id}", json={"description": "changed"}, headers=headers),
        c.delete(f"/v1/datasets/{dataset_id}", headers=headers),
        c.get(f"/v1/datasets/{dataset_id}/cases", headers=headers),
        c.post(f"/v1/datasets/{dataset_id}/cases", json=_case("foreign"), headers=headers),
        c.get(f"/v1/datasets/{dataset_id}/cases/{case['id']}", headers=headers),
        c.put(f"/v1/datasets/{dataset_id}/cases/{case['id']}", json=_case(), headers=headers),
        c.delete(f"/v1/datasets/{dataset_id}/cases/{case['id']}", headers=headers),
        c.post(
            f"/v1/datasets/{dataset_id}/import",
            content=_jsonl(_case("foreign-import")),
            headers=headers | {"Content-Type": "application/x-ndjson"},
        ),
        c.get(f"/v1/datasets/{dataset_id}/export", headers=headers),
        c.post(f"/v1/datasets/{dataset_id}/snapshots", json={}, headers=headers),
        c.get(f"/v1/datasets/{dataset_id}/snapshots", headers=headers),
        c.get(f"/v1/snapshots/{snapshot['id']}", headers=headers),
        c.get(f"/v1/snapshots/{snapshot['id']}/cases", headers=headers),
        c.get(f"/v1/snapshots/{snapshot['id']}/export", headers=headers),
        c.get(f"/v1/traces/{'1' * 32}/case-template", headers=headers),
    ]
    assert [response.status_code for response in calls] == [404] * len(calls)
    assert c.get("/v1/evaluators", headers=headers).status_code == 200
    assert c.get("/v1/judge-rubrics", headers=headers).status_code == 200


def test_manifest_loader_idempotency_and_tamper_detection(client):
    _, _, project_id, factory = client
    result = load_synthetic(project_id, factory=factory)
    assert set(result) == {
        "support-v1",
        "retrieval-v1",
        "invoice-v1",
        "support-smoke-v1",
        "synthetic-500-v1",
    }
    assert result["synthetic-500-v1"] == 500
    assert sum(result.values()) >= 500
    with factory() as db:
        before = db.scalar(select(func.count()).select_from(DatasetSnapshot))
        assert db.scalar(select(func.count()).select_from(DatasetCase)) >= 500
    load_synthetic(project_id, factory=factory)
    with factory() as db:
        after = db.scalar(select(func.count()).select_from(DatasetSnapshot))
    assert before == after == 5
    manifest = json.loads((DATA_DIR / "MANIFEST.json").read_text(encoding="utf-8"))
    files = {path.name: path.read_bytes() for path in DATA_DIR.glob("*.jsonl")}
    files["support-v1.jsonl"] += b" "
    with pytest.raises(ValueError, match="manifest mismatch"):
        load_synthetic(project_id, factory=factory, manifest_data=manifest, file_data=files)


def test_registry_routes_include_every_evaluator_example_and_rubric(client):
    c, key, _, _ = client
    from tracepilot_eval.evaluators import list as expected_evaluators
    from tracepilot_eval.judge import RUBRICS

    response = c.get("/v1/evaluators", headers=_mutation_headers(c, key))
    assert response.status_code == 200
    values = response.json()
    assert {value["name"] for value in values} == {value.name for value in expected_evaluators()}
    assert all(value["examples"] and "config_schema" in value for value in values)
    rubrics = c.get("/v1/judge-rubrics", headers=_mutation_headers(c, key)).json()
    assert {value["name"] for value in rubrics} == set(RUBRICS)


def test_dataset_audit_records_create_import_and_snapshot_counts(client):
    c, key, project_id, factory = client
    _set_admin(c, factory, project_id)
    dataset_id = _new_dataset(c, key)
    imported = c.post(
        f"/v1/datasets/{dataset_id}/import",
        content=_jsonl(_case("audit-1"), _case("audit-2")),
        headers=_mutation_headers(c, key) | {"Content-Type": "application/x-ndjson"},
    )
    assert imported.json()["imported"] == 2
    c.post(f"/v1/datasets/{dataset_id}/snapshots", json={}, headers=_mutation_headers(c, key))
    with factory() as db:
        rows = db.execute(
            text(
                "SELECT action, metadata FROM audit_events WHERE project_id=:pid "
                "ORDER BY created_at"
            ),
            {"pid": project_id},
        ).all()
    actions = [row[0] for row in rows]
    assert actions == ["dataset.created", "dataset.imported", "dataset.snapshot_created"]
    assert rows[1][1]["imported"] == 2
    assert "input" not in json.dumps(rows[1][1])
