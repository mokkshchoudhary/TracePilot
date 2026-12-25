import secrets
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from tracepilot_api.datasets import load_synthetic
from tracepilot_api.db import get_db
from tracepilot_api.main import create_app
from tracepilot_api.models import (
    ApiKey,
    AuthSession,
    DatasetSnapshot,
    EvaluationRun,
    HumanLabel,
    Membership,
    Organization,
    Project,
    RunItem,
    RunResult,
    SnapshotCase,
    User,
)
from tracepilot_api.security import digest, issue_key
from tracepilot_eval.cases import validate_case
from tracepilot_eval.evaluators import get
from tracepilot_eval.providers.mock import generate


def _headers(key):
    return {"Authorization": f"Bearer {key}"}


def _snapshot(factory, project_id):
    load_synthetic(project_id, factory=factory)
    with factory() as db:
        return db.scalar(
            select(DatasetSnapshot)
            .where(
                DatasetSnapshot.project_id == project_id,
                DatasetSnapshot.name.like("support-smoke-v1@%"),
            )
            .order_by(DatasetSnapshot.version.desc())
        )


def _wait(client, headers, run_id, timeout=10):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        response = client.get(f"/v1/runs/{run_id}", headers=headers)
        assert response.status_code == 200, response.text
        if response.json()["status"] in {"succeeded", "failed", "cancelled"}:
            return response.json()
        time.sleep(0.05)
    pytest.fail("evaluation run did not reach a terminal state")


def _request(snapshot_id, **overrides):
    return {
        "snapshot_id": str(snapshot_id),
        "name": "smoke run",
        "provider": "mock",
        "model": "mock-medium",
        "params": {},
        "prompt_text": "Use tools, cite sources and return structured JSON when appropriate.",
        "evaluators": [
            {"name": "task_completion", "version": "1", "config": {}},
            {"name": "tool_choice", "version": "1", "config": {}},
            {
                "name": "keyword",
                "version": "1",
                "config": {"keywords": ["synthetic"], "mode": "any"},
            },
        ],
        "judge_rubrics": [{"name": "relevance", "version": "1"}],
        "seed": 20261222,
        **overrides,
    }


def test_worker_smoke_exact_scores_items_sse_and_idempotent_redelivery(client, evaluation_worker):
    api, key, project_id, factory = client
    headers = _headers(key)
    snapshot = _snapshot(factory, project_id)
    created = api.post("/v1/runs", headers=headers, json=_request(snapshot.id))
    assert created.status_code == 202, created.text
    run_id = created.json()["id"]
    detail = _wait(api, headers, run_id)
    assert detail["status"] == "succeeded"
    items = api.get(f"/v1/runs/{run_id}/items", headers=headers).json()["items"]
    assert len(items) == snapshot.case_count
    filtered = api.get(f"/v1/runs/{run_id}/items?evaluator=keyword", headers=headers).json()[
        "items"
    ]
    assert len(filtered) == snapshot.case_count
    with factory() as db:
        cases = db.scalars(
            select(SnapshotCase)
            .where(SnapshotCase.snapshot_id == snapshot.id)
            .order_by(SnapshotCase.position)
        ).all()
        expected = {}
        for row in cases:
            case, errors = validate_case(row.content)
            assert not errors and case is not None
            output = generate(
                case,
                "Use tools, cite sources and return structured JSON when appropriate.",
                "mock-medium",
                {},
                20261222,
            )
            expected[row.external_id] = {
                name: get(name, "1").evaluate(case, output, config).score
                for name, config in [
                    ("task_completion", {}),
                    ("tool_choice", {}),
                    ("keyword", {"keywords": ["synthetic"], "mode": "any"}),
                ]
            }
        item_id = uuid.UUID(items[0]["id"])
        before = db.scalar(
            select(func.count())
            .select_from(RunResult)
            .join(RunItem)
            .where(RunItem.run_id == uuid.UUID(run_id))
        )
    for row in items:
        actual = {
            result["name"]: result["score"]
            for result in row["results"]
            if result["kind"] == "evaluator"
        }
        assert actual == pytest.approx(expected[row["external_id"]])
    from tracepilot_api.jobs import execute_item

    assert execute_item(str(item_id)) == {"claimed": False}
    with factory() as db:
        after = db.scalar(
            select(func.count())
            .select_from(RunResult)
            .join(RunItem)
            .where(RunItem.run_id == uuid.UUID(run_id))
        )
    assert after == before
    deep = api.get(f"/v1/runs/{run_id}/items/{items[0]['id']}", headers=headers)
    assert deep.status_code == 200
    assert deep.json()["content"]["external_id"] == items[0]["external_id"]
    assert deep.json()["output"]["text"]
    sse = api.get(f"/v1/runs/{run_id}/events", headers=headers)
    assert sse.status_code == 200
    assert "event: progress" in sse.text and "event: done" in sse.text
    assert all(
        item["simulated"] for row in items for item in row["results"] if item["kind"] == "judge"
    )


def test_stalled_dispatch_recovery_requeues_an_undispatched_item(client, evaluation_worker):
    api, key, project_id, factory = client
    snapshot = _snapshot(factory, project_id)
    headers = _headers(key)
    response = api.post("/v1/runs", headers=headers, json=_request(snapshot.id))
    assert response.status_code == 202, response.text
    from tracepilot_api.jobs import recover_stalled

    with factory.begin() as db:
        run = db.get(EvaluationRun, uuid.UUID(response.json()["id"]))
        first = db.scalar(
            select(RunItem).where(RunItem.run_id == run.id).order_by(RunItem.position)
        )
        first.status, first.dispatched_at, first.finished_at = "queued", None, None
        first.lease_expires_at = None
    assert recover_stalled() >= 1
    final = _wait(api, headers, response.json()["id"])
    assert final["status"] == "succeeded"


def test_cancel_and_retry_failed_endpoints_are_project_scoped(client, evaluation_worker):
    api, key, project_id, factory = client
    snapshot = _snapshot(factory, project_id)
    headers = _headers(key)
    response = api.post("/v1/runs", headers=headers, json=_request(snapshot.id, provider="broken"))
    assert response.status_code == 422  # live providers are disabled
    response = api.post("/v1/runs", headers=headers, json=_request(snapshot.id))
    run_id = response.json()["id"]
    final = _wait(api, headers, run_id)
    assert final["status"] == "succeeded"
    assert api.post(f"/v1/runs/{run_id}/cancel", headers=headers).status_code == 200
    retried = api.post(f"/v1/runs/{run_id}/retry-failed", headers=headers)
    assert retried.status_code == 202 and retried.json()["queued"] == 0


def test_ollama_run_is_disabled_by_default_and_queued_item_fails_closed(
    client, evaluation_worker, monkeypatch
):
    api, key, project_id, factory = client
    snapshot = _snapshot(factory, project_id)
    monkeypatch.setenv("TRACEPILOT_ENABLE_LIVE_PROVIDERS", "false")
    from tracepilot_api.config import get_settings

    get_settings.cache_clear()
    from tracepilot_api import jobs
    from tracepilot_api.routes import runs as run_routes

    monkeypatch.setattr(run_routes, "dispatch_item", lambda _item_id: None)
    response = api.post(
        "/v1/runs", headers=_headers(key), json=_request(snapshot.id, provider="ollama")
    )
    assert response.status_code == 422
    monkeypatch.setenv("TRACEPILOT_ENABLE_LIVE_PROVIDERS", "true")
    get_settings.cache_clear()
    response = api.post(
        "/v1/runs", headers=_headers(key), json=_request(snapshot.id, provider="ollama")
    )
    assert response.status_code == 202, response.text
    with factory() as db:
        item_id = db.scalar(
            select(RunItem.id).where(RunItem.run_id == uuid.UUID(response.json()["id"]))
        )
    monkeypatch.setenv("TRACEPILOT_ENABLE_LIVE_PROVIDERS", "false")
    get_settings.cache_clear()
    assert jobs.execute_item(str(item_id)) == {"failed": True}
    with factory() as db:
        item = db.get(RunItem, item_id)
        assert item.error_type == "provider_not_configured"
    get_settings.cache_clear()


def test_run_isolation_and_reviewer_agreement_empty(client, evaluation_worker):
    api, key, project_id, factory = client
    headers = _headers(key)
    snapshot = _snapshot(factory, project_id)
    created = api.post("/v1/runs", headers=headers, json=_request(snapshot.id))
    run_id = created.json()["id"]
    assert api.get(f"/v1/runs/{uuid.uuid4()}", headers=headers).status_code == 404
    assert api.get(f"/v1/runs/{run_id}/agreement", headers=headers).status_code == 200
    agreement = api.get(f"/v1/runs/{run_id}/agreement", headers=headers).json()
    assert agreement["items"][0]["percent_agreement"] is None
    assert agreement["items"][0]["reason"] == "no human labels yet"


def test_transient_provider_failure_retries_and_succeeds(client, evaluation_worker, monkeypatch):
    api, key, project_id, factory = client
    snapshot = _snapshot(factory, project_id)
    from tracepilot_api import jobs

    calls = {"n": 0}

    def flaky(case, prompt_text, model, params, seed):
        calls["n"] += 1
        if calls["n"] == 1:
            raise TimeoutError("synthetic timeout")
        return generate(case, prompt_text, model, params, seed)

    monkeypatch.setattr(jobs, "PROVIDER_GENERATOR", flaky)
    from tracepilot_api.routes import runs as run_routes

    monkeypatch.setattr(run_routes, "dispatch_item", lambda _item_id: None)
    response = api.post(
        "/v1/runs",
        headers=_headers(key),
        json=_request(
            snapshot.id, evaluators=[{"name": "keyword", "config": {"keywords": ["synthetic"]}}]
        ),
    )
    assert response.status_code == 202, response.text
    with factory() as db:
        item_id = db.scalar(
            select(RunItem.id).where(RunItem.run_id == uuid.UUID(response.json()["id"]))
        )
    assert jobs.execute_item(str(item_id)) == {"retry": True}
    final = _wait(api, _headers(key), response.json()["id"])
    assert final["status"] == "succeeded"
    with factory() as db:
        attempts = db.scalar(
            select(func.max(RunItem.attempts)).where(
                RunItem.run_id == uuid.UUID(response.json()["id"])
            )
        )
    assert attempts == 2


def test_redis_connection_error_is_retried(client, evaluation_worker, monkeypatch):
    import redis

    api, key, project_id, factory = client
    snapshot = _snapshot(factory, project_id)
    from tracepilot_api import jobs
    from tracepilot_api.routes import runs as run_routes

    monkeypatch.setattr(run_routes, "dispatch_item", lambda _item_id: None)
    monkeypatch.setattr(jobs, "dispatch_item", lambda _item_id: None)
    created = api.post("/v1/runs", headers=_headers(key), json=_request(snapshot.id)).json()
    with factory() as db:
        item_id = db.scalar(
            select(RunItem.id).where(RunItem.run_id == uuid.UUID(created["id"])).limit(1)
        )
    slot = jobs.provider_slot

    def dropped(_provider):
        raise redis.ConnectionError("synthetic dropped connection")

    monkeypatch.setattr(jobs, "provider_slot", dropped)
    assert jobs.execute_item(str(item_id)) == {"retry": True}
    monkeypatch.setattr(jobs, "provider_slot", slot)
    assert jobs.execute_item(str(item_id)) == {"succeeded": True}


def test_permanent_provider_failure_fails_once_and_retry_failed_resets(
    client, evaluation_worker, monkeypatch
):
    api, key, project_id, factory = client
    snapshot = _snapshot(factory, project_id)
    from tracepilot_api import jobs

    monkeypatch.setattr(
        jobs,
        "PROVIDER_GENERATOR",
        lambda *_args: (_ for _ in ()).throw(ValueError("safe synthetic failure")),
    )
    from tracepilot_api.routes import runs as run_routes

    monkeypatch.setattr(run_routes, "dispatch_item", lambda _item_id: None)
    response = api.post(
        "/v1/runs",
        headers=_headers(key),
        json=_request(
            snapshot.id, evaluators=[{"name": "keyword", "config": {"keywords": ["synthetic"]}}]
        ),
    )
    with factory() as db:
        item_ids = db.scalars(
            select(RunItem.id).where(RunItem.run_id == uuid.UUID(response.json()["id"]))
        ).all()
    for item_id in item_ids:
        assert jobs.execute_item(str(item_id)) == {"failed": True}
    final = api.get(f"/v1/runs/{response.json()['id']}", headers=_headers(key)).json()
    assert final["status"] == "failed"
    assert final["failed"] == snapshot.case_count
    monkeypatch.setattr(run_routes, "dispatch_item", jobs.dispatch_item)
    retry = api.post(f"/v1/runs/{response.json()['id']}/retry-failed", headers=_headers(key))
    assert retry.status_code == 202 and retry.json()["queued"] == snapshot.case_count
    retried_final = _wait(api, _headers(key), response.json()["id"])
    assert retried_final["status"] == "succeeded"


def test_two_workers_finishing_the_last_items_together_close_the_run(client, monkeypatch):
    api, key, project_id, factory = client
    snapshot = _snapshot(factory, project_id)
    from tracepilot_api.jobs import _finish
    from tracepilot_api.routes import runs as run_routes

    monkeypatch.setattr(run_routes, "dispatch_item", lambda _item_id: None)
    created = api.post("/v1/runs", headers=_headers(key), json=_request(snapshot.id)).json()
    run_id = uuid.UUID(created["id"])
    with factory.begin() as db:
        items = db.scalars(select(RunItem).where(RunItem.run_id == run_id)).all()
        for item in items:
            item.status = "succeeded"
        last = [item.id for item in items[-2:]]
        for item in items[-2:]:
            item.status = "running"

    def finish_item(db, item_id):
        db.get(RunItem, item_id).status = "succeeded"
        _finish(db, db.get(EvaluationRun, run_id))

    def second_worker():
        with factory.begin() as db:
            finish_item(db, last[1])

    with ThreadPoolExecutor(1) as pool:
        with factory.begin() as db:
            finish_item(db, last[0])
            # The second worker overlaps this open transaction, so it cannot see last[0] finish.
            other = pool.submit(second_worker)
            time.sleep(0.5)
        other.result(timeout=10)

    with factory() as db:
        run = db.get(EvaluationRun, run_id)
        assert run.status == "succeeded"
        assert run.succeeded == len(items)
        assert run.finished_at is not None


def test_cancel_queued_run_marks_items_cancelled_without_results(
    client, evaluation_worker, monkeypatch
):
    api, key, project_id, factory = client
    snapshot = _snapshot(factory, project_id)
    from tracepilot_api.routes import runs as run_routes

    monkeypatch.setattr(run_routes, "dispatch_item", lambda _item_id: None)
    created = api.post("/v1/runs", headers=_headers(key), json=_request(snapshot.id)).json()
    cancelled = api.post(f"/v1/runs/{created['id']}/cancel", headers=_headers(key))
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "cancelled"
    with factory() as db:
        assert (
            db.scalar(
                select(func.count())
                .select_from(RunItem)
                .where(RunItem.run_id == uuid.UUID(created["id"]), RunItem.status == "cancelled")
            )
            == snapshot.case_count
        )
        assert (
            db.scalar(
                select(func.count())
                .select_from(RunResult)
                .join(RunItem)
                .where(RunItem.run_id == uuid.UUID(created["id"]))
            )
            == 0
        )


def test_running_item_honours_cooperative_cancellation(client, evaluation_worker, monkeypatch):
    api, key, project_id, factory = client
    snapshot = _snapshot(factory, project_id)
    from tracepilot_api.routes import runs as run_routes

    monkeypatch.setattr(run_routes, "dispatch_item", lambda _item_id: None)
    created = api.post("/v1/runs", headers=_headers(key), json=_request(snapshot.id)).json()
    with factory.begin() as db:
        item = db.scalar(
            select(RunItem)
            .where(RunItem.run_id == uuid.UUID(created["id"]))
            .order_by(RunItem.position)
        )
        item.status, item.lease_owner = "running", "interrupted-evaluator"
        item.lease_expires_at = datetime.now(UTC) - timedelta(seconds=1)
    cancelled = api.post(f"/v1/runs/{created['id']}/cancel", headers=_headers(key))
    assert cancelled.status_code == 200
    from tracepilot_api.jobs import execute_item

    assert execute_item(str(item.id)) == {"cancelled": True}
    final = api.get(f"/v1/runs/{created['id']}", headers=_headers(key)).json()
    assert final["status"] == "cancelled"
    assert final["cancelled"] == snapshot.case_count


def test_expired_running_lease_is_recovered_after_worker_interruption(client, evaluation_worker):
    api, key, project_id, factory = client
    snapshot = _snapshot(factory, project_id)
    created = api.post("/v1/runs", headers=_headers(key), json=_request(snapshot.id)).json()
    _wait(api, _headers(key), created["id"])
    with factory.begin() as db:
        item = db.scalar(
            select(RunItem)
            .where(RunItem.run_id == uuid.UUID(created["id"]))
            .order_by(RunItem.position)
        )
        item.status, item.lease_owner = "running", "interrupted-worker"
        item.lease_expires_at = datetime.now(UTC) - timedelta(seconds=1)
    from tracepilot_api.jobs import recover_stalled

    assert recover_stalled() >= 1
    _wait(api, _headers(key), created["id"])
    with factory() as db:
        assert (
            db.scalar(
                select(func.count())
                .select_from(RunResult)
                .join(RunItem)
                .where(RunItem.id == item.id)
            )
            == 4
        )


def _viewer_client(factory, project_id):
    app = create_app()

    def override():
        with factory() as db:
            yield db

    app.dependency_overrides[get_db] = override
    with factory.begin() as db:
        project = db.get(Project, project_id)
        user = User(
            email=f"{uuid.uuid4().hex}@example.test", display_name="Viewer", password_hash="unused"
        )
        db.add(user)
        db.flush()
        db.add(Membership(organization_id=project.organization_id, user_id=user.id, role="viewer"))
        token, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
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
    api = TestClient(app)
    api.cookies.set("tp_session", token)
    return api, {"X-TracePilot-Project": str(project_id), "X-CSRF-Token": csrf}


def test_viewer_can_read_scores_but_not_inputs_outputs_or_create_runs(client, evaluation_worker):
    api, key, project_id, factory = client
    snapshot = _snapshot(factory, project_id)
    created = api.post("/v1/runs", headers=_headers(key), json=_request(snapshot.id)).json()
    _wait(api, _headers(key), created["id"])
    viewer, headers = _viewer_client(factory, project_id)
    item = viewer.get(f"/v1/runs/{created['id']}/items", headers=headers).json()["items"][0]
    assert item["results"] and "content" not in item and "output" not in item
    denied = viewer.post(f"/v1/runs/{created['id']}/cancel", headers=headers)
    assert denied.status_code == 403
    denied = viewer.post("/v1/runs", headers=headers, json=_request(snapshot.id))
    assert denied.status_code == 403


def test_agreement_endpoint_uses_two_human_labels_and_kappa(client, evaluation_worker):
    api, key, project_id, factory = client
    snapshot = _snapshot(factory, project_id)
    created = api.post("/v1/runs", headers=_headers(key), json=_request(snapshot.id)).json()
    _wait(api, _headers(key), created["id"])
    with factory.begin() as db:
        reviewers = [
            User(
                email=f"{uuid.uuid4().hex}@example.test",
                display_name="Reviewer",
                password_hash="unused",
            )
            for _ in range(2)
        ]
        db.add_all(reviewers)
        db.flush()
        rows = (
            db.execute(
                select(RunResult.id)
                .join(RunItem)
                .where(RunItem.run_id == uuid.UUID(created["id"]), RunResult.kind == "judge")
                .order_by(RunItem.position)
                .limit(2)
            )
            .scalars()
            .all()
        )
        for result_id, labels in zip(rows, [(4, 4), (2, 2)], strict=True):
            db.add_all(
                [
                    HumanLabel(
                        project_id=project_id,
                        run_result_id=result_id,
                        reviewer_user_id=reviewers[index].id,
                        score=score,
                    )
                    for index, score in enumerate(labels)
                ]
            )
    agreement = api.get(f"/v1/runs/{created['id']}/agreement", headers=_headers(key)).json()[
        "items"
    ][0]
    assert agreement["paired_count"] == 2
    assert agreement["percent_agreement"] == 1
    assert agreement["cohens_kappa"] == 1


def test_project_key_cannot_read_another_projects_runs(client, evaluation_worker):
    api, key, project_id, factory = client
    snapshot = _snapshot(factory, project_id)
    created = api.post("/v1/runs", headers=_headers(key), json=_request(snapshot.id)).json()
    _wait(api, _headers(key), created["id"])
    with factory.begin() as db:
        other_org = Organization(name="separate run tenant")
        db.add(other_org)
        db.flush()
        other_project = Project(name="separate", organization_id=other_org.id)
        db.add(other_project)
        db.flush()
        other_key, key_digest = issue_key()
        db.add(
            ApiKey(
                project_id=other_project.id,
                key_digest=key_digest,
                scopes=["traces:read", "evaluations:run"],
            )
        )
    assert api.get("/v1/runs", headers=_headers(other_key)).json()["items"] == []
    assert api.get(f"/v1/runs/{created['id']}", headers=_headers(other_key)).status_code == 404


def test_redis_provider_semaphore_never_exceeds_configured_limit(
    client, evaluation_worker, monkeypatch
):
    monkeypatch.setenv("PROVIDER_CONCURRENCY", "limited=2")
    from tracepilot_api.config import get_settings
    from tracepilot_api.jobs import provider_slot

    get_settings.cache_clear()
    counts = {"active": 0, "maximum": 0}
    import threading

    lock = threading.Lock()

    def occupy():
        with provider_slot("limited"):
            with lock:
                counts["active"] += 1
                counts["maximum"] = max(counts["maximum"], counts["active"])
            time.sleep(0.04)
            with lock:
                counts["active"] -= 1

    try:
        with ThreadPoolExecutor(max_workers=8) as pool:
            list(pool.map(lambda _index: occupy(), range(8)))
        assert counts["maximum"] == 2
    finally:
        get_settings.cache_clear()
