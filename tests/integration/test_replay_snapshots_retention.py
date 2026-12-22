"""Milestone 6 replay, encrypted snapshot and retention integration checks."""

import base64
import json
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import select

from tracepilot_api.models import (
    ApiKey,
    AuditEvent,
    AuthSession,
    Dataset,
    DatasetCase,
    DatasetSnapshot,
    EvaluationRun,
    Membership,
    ModelPrice,
    Project,
    Replay,
    RunItem,
    RunResult,
    Trace,
    TraceSnapshot,
    User,
)
from tracepilot_api.security import digest, issue_key


def _trace(client, key, trace_id="a" * 32):
    now = datetime.now(UTC)
    response = client.post(
        "/v1/traces",
        headers={"Authorization": f"Bearer {key}"},
        json={
            "trace_id": trace_id,
            "spans": [
                {
                    "span_id": "a" * 16,
                    "name": "support.request",
                    "kind": "internal",
                    "started_at": now.isoformat(),
                    "ended_at": (now + timedelta(milliseconds=5)).isoformat(),
                    "status": "ok",
                    "model": "mock-support-v1",
                    "prompt_version": "support@1",
                }
            ],
        },
    )
    assert response.status_code == 201
    return trace_id


def _snapshot_key():
    return base64.urlsafe_b64encode(b"S" * 32).decode().rstrip("=")


def _snapshot(client, key, trace_id):
    return client.post(
        "/v1/trace-snapshots",
        headers={"Authorization": f"Bearer {key}"},
        json={
            "trace_id": trace_id,
            "opt_in": True,
            "content": {"input": {"email": "dev@example.test"}, "output": "ok"},
        },
    )


def _owner_cookie(client_tuple):
    client, _, project_id, factory = client_tuple
    with factory.begin() as db:
        project = db.get(Project, project_id)
        user = User(
            email=f"owner-{uuid.uuid4().hex}@example.test",
            display_name="Owner",
            password_hash="unused",
        )
        db.add(user)
        db.flush()
        db.add(Membership(organization_id=project.organization_id, user_id=user.id, role="owner"))
        raw = "owner-session-" + uuid.uuid4().hex
        csrf = "csrf-" + uuid.uuid4().hex
        db.add(
            AuthSession(
                user_id=user.id,
                token_digest=digest(raw),
                csrf_digest=digest(csrf),
                expires_at=datetime.now(UTC) + timedelta(days=1),
                absolute_expires_at=datetime.now(UTC) + timedelta(days=2),
            )
        )
    client.cookies.set("tp_session", raw)
    return {"X-TracePilot-Project": str(project_id), "X-CSRF-Token": csrf}, project_id


def test_snapshot_policy_disabled_by_default(client):
    tc, key, _, _ = client
    trace_id = _trace(tc, key)
    response = _snapshot(tc, key, trace_id)
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "policy_disabled"


def test_snapshot_storage_disabled_without_key_but_synthetic_replay_works(client):
    tc, key, _, _ = client
    trace_id = _trace(tc, key)
    owner, project_id = _owner_cookie(client)
    assert (
        tc.put(
            f"/v1/projects/{project_id}/snapshot-policy", headers=owner, json={"enabled": True}
        ).status_code
        == 200
    )
    response = _snapshot(tc, key, trace_id)
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "snapshot_storage_disabled"
    replay = tc.post(
        f"/v1/traces/{trace_id}/replays",
        headers=owner,
        json={
            "source": "synthetic",
            "input": {"question": "synthetic"},
            "candidate": {"provider": "mock", "model": "mock-medium", "prompt": "Answer"},
        },
    )
    assert replay.status_code == 201


def test_invalid_snapshot_key_is_reported_as_storage_unavailable(client):
    tc, key, project_id, _ = client
    trace_id = _trace(tc, key)
    tc.app.state.settings.snapshot_key = "not-valid-base64-key"
    owner, _ = _owner_cookie(client)
    policy = tc.put(
        f"/v1/projects/{project_id}/snapshot-policy",
        headers=owner,
        json={"enabled": True},
    )
    assert policy.status_code == 200
    assert policy.json()["storage_available"] is False
    assert _snapshot(tc, key, trace_id).status_code == 503


def test_preview_redacts_email_phone_card_and_configured_fields_without_storage(client):
    tc, key, project_id, _ = client
    trace_id = _trace(tc, key)
    owner, _ = _owner_cookie(client)
    assert (
        tc.put(
            f"/v1/projects/{project_id}/snapshot-policy",
            headers=owner,
            json={"enabled": True, "redact_fields": ["customer_name"]},
        ).status_code
        == 200
    )
    marker = "PrivateNameMarker"
    response = tc.post(
        "/v1/trace-snapshots/preview",
        headers={"Authorization": f"Bearer {key}"},
        json={
            "trace_id": trace_id,
            "content": {
                "email": "person@example.test",
                "phone": "+1 202-555-0198",
                "card": "4111 1111 1111 1111",
                "customer_name": marker,
            },
        },
    )
    assert response.status_code == 200
    data = response.json()
    encoded = json.dumps(data)
    assert (
        "person@example.test" not in encoded
        and "+1 202-555-0198" not in encoded
        and "4111 1111 1111 1111" not in encoded
        and marker not in encoded
    )
    assert len(data["redactions"]) >= 4
    with client[3]() as db:
        assert db.scalar(select(TraceSnapshot.id)) is None


def test_capture_redacts_and_persists_ciphertext_only(client, caplog):
    tc, key, project_id, factory = client
    trace_id = _trace(tc, key)
    tc.app.state.settings.snapshot_key = _snapshot_key()
    owner, _ = _owner_cookie(client)
    tc.put(
        f"/v1/projects/{project_id}/snapshot-policy",
        headers=owner,
        json={"enabled": True, "redact_fields": ["private_marker"]},
    )
    marker = "NeverPersistThisMarker"
    response = _snapshot(tc, key, trace_id)
    assert response.status_code == 201
    row_id = uuid.UUID(response.json()["id"])
    with factory() as db:
        row = db.get(TraceSnapshot, row_id)
        assert marker.encode() not in row.ciphertext
        assert b"person@example.test" not in row.ciphertext
    assert marker not in caplog.text
    content = tc.get(f"/v1/trace-snapshots/{row_id}", headers=owner)
    assert content.status_code == 200
    assert "[EMAIL_REDACTED]" in json.dumps(content.json())


def test_capture_redacts_phone_card_and_configured_field_before_encryption(client):
    tc, key, project_id, factory = client
    trace_id = _trace(tc, key)
    tc.app.state.settings.snapshot_key = _snapshot_key()
    owner, _ = _owner_cookie(client)
    tc.put(
        f"/v1/projects/{project_id}/snapshot-policy",
        headers=owner,
        json={"enabled": True, "redact_fields": ["customer_name"]},
    )
    marker = "PrivateCaptureMarker"
    response = tc.post(
        "/v1/trace-snapshots",
        headers={"Authorization": f"Bearer {key}"},
        json={
            "trace_id": trace_id,
            "opt_in": True,
            "content": {
                "input": {
                    "phone": "+1 202-555-0198",
                    "card": "4111 1111 1111 1111",
                    "customer_name": marker,
                }
            },
        },
    )
    assert response.status_code == 201
    stored = tc.get(f"/v1/trace-snapshots/{response.json()['id']}", headers=owner).json()
    content = json.dumps(stored["content"])
    assert "202-555" not in content
    assert "4111 1111 1111 1111" not in content
    assert marker not in content
    assert "[PHONE_REDACTED]" in content
    assert "[CARD_REDACTED]" in content
    assert "[REDACTED]" in content
    with factory() as db:
        row = db.get(TraceSnapshot, uuid.UUID(response.json()["id"]))
        assert marker.encode() not in row.ciphertext


@pytest.mark.parametrize(
    "secret",
    ["Bearer abcdefghijklmnop", "tp_abcdefghijklmnopqrstuvwxyz", "-----BEGIN PRIVATE KEY-----"],
)
def test_credentials_rejected_without_rows(client, secret):
    tc, key, project_id, factory = client
    trace_id = _trace(tc, key)
    tc.app.state.settings.snapshot_key = _snapshot_key()
    owner, _ = _owner_cookie(client)
    tc.put(f"/v1/projects/{project_id}/snapshot-policy", headers=owner, json={"enabled": True})
    result = tc.post(
        "/v1/trace-snapshots",
        headers={"Authorization": f"Bearer {key}"},
        json={"trace_id": trace_id, "opt_in": True, "content": {"input": secret}},
    )
    assert result.status_code == 422
    assert result.json()["error"]["code"] == "credentials_not_allowed"
    with factory() as db:
        assert db.scalar(select(TraceSnapshot.id)) is None


def test_snapshot_policy_size_limit_is_413(client):
    tc, key, project_id, _ = client
    trace_id = _trace(tc, key)
    tc.app.state.settings.snapshot_key = _snapshot_key()
    owner, _ = _owner_cookie(client)
    tc.put(
        f"/v1/projects/{project_id}/snapshot-policy",
        headers=owner,
        json={"enabled": True, "max_bytes": 32},
    )
    result = tc.post(
        "/v1/trace-snapshots/preview",
        headers={"Authorization": f"Bearer {key}"},
        json={"trace_id": trace_id, "content": {"input": "x" * 80}},
    )
    assert result.status_code == 413


def test_expired_snapshot_returns_410(client):
    tc, key, project_id, factory = client
    trace_id = _trace(tc, key)
    tc.app.state.settings.snapshot_key = _snapshot_key()
    owner, _ = _owner_cookie(client)
    tc.put(f"/v1/projects/{project_id}/snapshot-policy", headers=owner, json={"enabled": True})
    response = _snapshot(tc, key, trace_id)
    row_id = uuid.UUID(response.json()["id"])
    with factory.begin() as db:
        db.get(TraceSnapshot, row_id).expires_at = datetime.now(UTC) - timedelta(seconds=1)
    assert tc.get(f"/v1/trace-snapshots/{row_id}", headers=owner).status_code == 410


def test_tenant_cannot_read_other_project_snapshot(client):
    tc, key, project_id, factory = client
    trace_id = _trace(tc, key)
    tc.app.state.settings.snapshot_key = _snapshot_key()
    owner, _ = _owner_cookie(client)
    tc.put(f"/v1/projects/{project_id}/snapshot-policy", headers=owner, json={"enabled": True})
    response = _snapshot(tc, key, trace_id)
    snapshot_id = response.json()["id"]
    other = uuid.uuid4()
    with factory.begin() as db:
        project = db.get(Project, project_id)
        db.add(Project(id=other, name="other", organization_id=project.organization_id))
        db.flush()
        raw, key_digest = issue_key()
        db.add(ApiKey(project_id=other, key_digest=key_digest, scopes=["traces:read"]))
    assert (
        tc.get(
            f"/v1/trace-snapshots/{snapshot_id}", headers={"Authorization": f"Bearer {raw}"}
        ).status_code
        == 404
    )


def test_snapshot_aad_mismatch_fails_decryption(client):
    tc, key, project_id, factory = client
    trace_id = _trace(tc, key)
    tc.app.state.settings.snapshot_key = _snapshot_key()
    owner, _ = _owner_cookie(client)
    tc.put(f"/v1/projects/{project_id}/snapshot-policy", headers=owner, json={"enabled": True})
    response = _snapshot(tc, key, trace_id)
    snapshot_id = uuid.UUID(response.json()["id"])
    with factory.begin() as db:
        db.get(TraceSnapshot, snapshot_id).ciphertext = b"x" * 32
    assert tc.get(f"/v1/trace-snapshots/{snapshot_id}", headers=owner).status_code == 422


def test_snapshot_decryption_checks_project_and_snapshot_aad(client):
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    tc, key, project_id, factory = client
    trace_id = _trace(tc, key)
    tc.app.state.settings.snapshot_key = _snapshot_key()
    owner, _ = _owner_cookie(client)
    tc.put(f"/v1/projects/{project_id}/snapshot-policy", headers=owner, json={"enabled": True})
    response = _snapshot(tc, key, trace_id)
    snapshot_id = uuid.UUID(response.json()["id"])
    with factory.begin() as db:
        row = db.get(TraceSnapshot, snapshot_id)
        nonce = row.ciphertext[:12]
        row.ciphertext = nonce + AESGCM(b"S" * 32).encrypt(
            nonce, b'{"input":{}}', f"{uuid.uuid4()}:{snapshot_id}".encode()
        )
    assert tc.get(f"/v1/trace-snapshots/{snapshot_id}", headers=owner).status_code == 422


def test_replay_links_new_trace_and_returns_comparison_and_decimal_cost(client):
    tc, key, project_id, factory = client
    trace_id = _trace(tc, key)
    with factory.begin() as db:
        project = db.get(Project, project_id)
        db.add(
            ModelPrice(
                organization_id=project.organization_id,
                provider="mock",
                model="mock-medium",
                currency="USD",
                input_per_million=Decimal("1.25"),
                cached_input_per_million=Decimal("0.1"),
                output_per_million=Decimal("2.5"),
                effective_from=datetime.now(UTC) - timedelta(days=1),
                is_fictional=True,
            )
        )
    owner, _ = _owner_cookie(client)
    response = tc.post(
        f"/v1/traces/{trace_id}/replays",
        headers=owner,
        json={
            "source": "synthetic",
            "input": {"question": "synthetic"},
            "candidate": {
                "provider": "mock",
                "model": "mock-medium",
                "prompt_ref": "support@2",
                "prompt": "Answer clearly",
            },
        },
    )
    assert response.status_code == 201
    result = response.json()
    assert result["original"]["trace_id"] == trace_id
    assert Decimal(result["outcome"]["estimated_cost"]) > 0
    assert result["candidate"]["prompt_ref"] == "support@2"
    assert result["baseline"]["prompt_ref"] == "support@1"
    assert isinstance(result["outcome"]["estimated_cost"], str)
    with client[3]() as db:
        replay_trace = db.get(Trace, (client[2], result["replay_trace_id"]))
        assert replay_trace.replay_of_trace_id == trace_id
        record = db.get(Replay, uuid.UUID(result["id"]))
        assert record.status == "ok"


def test_replay_blocks_unrecorded_tool_without_side_effects(client):
    tc, key, project_id, factory = client
    trace_id = _trace(tc, key)
    with factory.begin() as db:
        dataset = Dataset(project_id=project_id, name="replay-case")
        db.add(dataset)
        db.flush()
        db.add(
            DatasetCase(
                project_id=project_id,
                dataset_id=dataset.id,
                external_id="c1",
                task="customer_support",
                input={"order": "synthetic"},
                reference_answer="ok",
                expected_tools=[{"name": "real_payment", "arguments": {}}],
                source_trace_id=trace_id,
                tags=[],
                expected_label="pass",
                metadata_json={"mock_responses": {}},
            )
        )
        db.flush()
        case_id = db.scalar(select(DatasetCase.id).where(DatasetCase.external_id == "c1"))
    owner, _ = _owner_cookie(client)
    response = tc.post(
        f"/v1/traces/{trace_id}/replays",
        headers=owner,
        json={
            "source": "case",
            "case_id": str(case_id),
            "candidate": {"provider": "mock", "model": "mock-large", "prompt": "call the tool"},
        },
    )
    assert response.status_code == 201
    assert response.json()["blocked_tool_calls"]
    assert response.json()["blocked_tool_calls"][0]["reason"] == "no_recorded_response"


def test_viewer_cannot_replay_or_read_snapshot_content(client):
    tc, key, project_id, _ = client
    trace_id = _trace(tc, key)
    tc.app.state.settings.snapshot_key = _snapshot_key()
    headers, _ = _owner_cookie(client)
    tc.put(f"/v1/projects/{project_id}/snapshot-policy", headers=headers, json={"enabled": True})
    snapshot = _snapshot(tc, key, trace_id).json()
    _, _, _, factory = client
    with factory.begin() as db:
        project = db.get(Project, project_id)
        user = User(
            email=f"viewer-{uuid.uuid4().hex}@example.test",
            display_name="Viewer",
            password_hash="unused",
        )
        db.add(user)
        db.flush()
        db.add(Membership(organization_id=project.organization_id, user_id=user.id, role="viewer"))
        raw, csrf = "viewer-" + uuid.uuid4().hex, "csrf-" + uuid.uuid4().hex
        db.add(
            AuthSession(
                user_id=user.id,
                token_digest=digest(raw),
                csrf_digest=digest(csrf),
                expires_at=datetime.now(UTC) + timedelta(days=1),
                absolute_expires_at=datetime.now(UTC) + timedelta(days=2),
            )
        )
    tc.cookies.set("tp_session", raw)
    viewer = {"X-TracePilot-Project": str(project_id)}
    assert (
        tc.post(
            f"/v1/traces/{trace_id}/replays",
            headers=viewer,
            json={"input": "safe", "candidate": {"provider": "mock", "model": "mock-medium"}},
        ).status_code
        == 403
    )
    assert tc.get(f"/v1/trace-snapshots/{snapshot['id']}", headers=viewer).status_code == 403


def test_project_keys_cannot_replay_or_read_snapshot_content(client):
    tc, key, project_id, _ = client
    trace_id = _trace(tc, key)
    tc.app.state.settings.snapshot_key = _snapshot_key()
    owner, _ = _owner_cookie(client)
    tc.put(
        f"/v1/projects/{project_id}/snapshot-policy",
        headers=owner,
        json={"enabled": True},
    )
    snapshot = _snapshot(tc, key, trace_id).json()
    headers = {"Authorization": f"Bearer {key}"}
    assert (
        tc.post(
            f"/v1/traces/{trace_id}/replays",
            headers=headers,
            json={"input": {"safe": True}, "candidate": {"provider": "mock"}},
        ).status_code
        == 403
    )
    assert tc.get(f"/v1/trace-snapshots/{snapshot['id']}", headers=headers).status_code == 403


def test_snapshot_policy_and_retention_changes_are_audited(client):
    tc, _, project_id, factory = client
    headers, _ = _owner_cookie(client)
    assert (
        tc.put(
            f"/v1/projects/{project_id}/snapshot-policy", headers=headers, json={"enabled": True}
        ).status_code
        == 200
    )
    assert (
        tc.put(
            f"/v1/projects/{project_id}/retention",
            headers=headers,
            json={
                "traces_days": 10,
                "snapshots_days": 4,
                "run_results_days": 20,
                "audit_days": 100,
            },
        ).status_code
        == 200
    )
    with factory() as db:
        actions = set(db.scalars(select(AuditEvent.action)))
    assert {"snapshot_policy.updated", "retention.updated"} <= actions


def test_retention_deletes_expired_trace_snapshot_and_results_in_bounded_batches(client):
    from tracepilot_api.retention import delete_expired

    tc, key, project_id, factory = client
    trace_id = _trace(tc, key)
    with factory.begin() as db:
        trace = db.get(Trace, (project_id, trace_id))
        trace.started_at = datetime.now(UTC) - timedelta(days=60, seconds=5)
        trace.ended_at = datetime.now(UTC) - timedelta(days=60)
        dataset = Dataset(project_id=project_id, name="retention-cases")
        db.add(dataset)
        db.flush()
        snapshot = DatasetSnapshot(
            project_id=project_id,
            dataset_id=dataset.id,
            version=1,
            name="retention",
            case_count=1,
            content_digest="a" * 64,
        )
        db.add(snapshot)
        db.flush()
        run = EvaluationRun(
            project_id=project_id,
            snapshot_id=snapshot.id,
            name="old",
            config={},
            config_digest="b" * 64,
            status="succeeded",
            total_cases=1,
            created_at=datetime.now(UTC) - timedelta(days=120),
        )
        db.add(run)
        db.flush()
        item = RunItem(
            project_id=project_id, run_id=run.id, position=0, external_id="old-case", content={}
        )
        db.add(item)
        db.flush()
        db.add(
            RunResult(
                project_id=project_id,
                run_item_id=item.id,
                kind="evaluator",
                name="task_completion",
                version="1",
                result_key="c" * 64,
                score=1,
                passed=True,
            )
        )
        db.flush()
        old_snapshot = TraceSnapshot(
            project_id=project_id,
            trace_id=trace_id,
            ciphertext=b"opaque",
            expires_at=datetime.now(UTC) - timedelta(days=1),
        )
        db.add(old_snapshot)
        db.flush()
        expired_snapshot_id = old_snapshot.id
    with factory.begin() as db:
        counts = delete_expired(db, datetime.now(UTC), batch_size=1)
        assert counts["traces"] == 1
        assert counts["snapshots"] == 1
        assert counts["run_results"] == 1
        assert db.get(Trace, (project_id, trace_id)) is None
        assert db.get(TraceSnapshot, expired_snapshot_id) is None
        assert db.scalar(select(RunResult.id)) is None
        case = db.scalar(select(DatasetCase).where(DatasetCase.external_id == "c1"))
        # Dataset case content survives, with its source link nulled by PostgreSQL.
        if case:
            assert case.source_trace_id is None
        assert (
            db.scalar(select(AuditEvent.id).where(AuditEvent.action == "retention.cleaned"))
            is not None
        )


def test_retention_keeps_unexpired_snapshot_but_trace_link_becomes_null(client):
    from tracepilot_api.retention import delete_expired

    tc, key, project_id, factory = client
    trace_id = _trace(tc, key)
    with factory.begin() as db:
        row = db.get(Trace, (project_id, trace_id))
        row.started_at = datetime.now(UTC) - timedelta(days=60, seconds=5)
        row.ended_at = datetime.now(UTC) - timedelta(days=60)
        snapshot = TraceSnapshot(
            project_id=project_id,
            trace_id=trace_id,
            ciphertext=b"opaque",
            expires_at=datetime.now(UTC) + timedelta(days=2),
        )
        db.add(snapshot)
        db.flush()
        snapshot_id = snapshot.id
    with factory.begin() as db:
        delete_expired(db, datetime.now(UTC), batch_size=10)
        kept = db.get(TraceSnapshot, snapshot_id)
        assert kept is not None and kept.trace_id is None


def test_replay_detail_reports_original_expired_after_retention(client):
    from tracepilot_api.retention import delete_expired

    tc, key, project_id, factory = client
    trace_id = _trace(tc, key)
    owner, _ = _owner_cookie(client)
    created = tc.post(
        f"/v1/traces/{trace_id}/replays",
        headers=owner,
        json={"input": {"safe": True}, "candidate": {"provider": "mock", "model": "mock-medium"}},
    )
    replay_id = created.json()["id"]
    with factory.begin() as db:
        trace = db.get(Trace, (project_id, trace_id))
        trace.started_at = datetime.now(UTC) - timedelta(days=60, seconds=5)
        trace.ended_at = datetime.now(UTC) - timedelta(days=60)
    with factory.begin() as db:
        delete_expired(db, datetime.now(UTC))
    assert (
        tc.get(f"/v1/replays/{replay_id}", headers=owner).json()["original"]["status"] == "expired"
    )
