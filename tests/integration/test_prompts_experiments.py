import json
import secrets
import threading
import time
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from sqlalchemy import func, select

from tracepilot_api.datasets import load_synthetic
from tracepilot_api.models import (
    AuditEvent,
    AuthSession,
    Experiment,
    ExperimentArm,
    ExperimentBudgetReservation,
    Membership,
    ModelPrice,
    Project,
    PromptVersion,
    RunItem,
    User,
)
from tracepilot_api.routes.prompts_experiments import seed_demo_prompts
from tracepilot_api.security import digest


def _headers(key):
    return {"Authorization": f"Bearer {key}"}


def _session(api, factory, project_id, role):
    with factory.begin() as db:
        project = db.get(Project, project_id)
        user = User(
            email=f"{uuid.uuid4().hex}@example.test",
            display_name="Developer",
            password_hash="unused",
        )
        db.add(user)
        db.flush()
        db.add(Membership(organization_id=project.organization_id, user_id=user.id, role=role))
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
    api.cookies.set("tp_session", token)
    return {"X-TracePilot-Project": str(project_id), "X-CSRF-Token": csrf}


def _developer(api, factory, project_id):
    return _session(api, factory, project_id, "developer")


def _prompt(api, headers, name="support", version=1):
    return api.post(
        "/v1/prompts",
        headers=headers,
        json={"name": name, "text": f"Prompt version {version} {{ {{bad}} }}"},
    )


def _make_prompt(api, headers, name="welcome"):
    response = api.post(
        "/v1/prompts",
        headers=headers,
        json={"name": name, "text": "Hello {{person}}", "variables": ["person"]},
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_prompt_create_versions_and_db_immutability(client):
    api, key, project_id, factory = client
    headers = _developer(api, factory, project_id)
    created = _make_prompt(api, headers)
    assert created["version"]["version"] == 1
    newer = api.post(
        "/v1/prompts/welcome/versions",
        headers=headers,
        json={"text": "Greetings {{person}}", "variables": ["person"]},
    )
    assert newer.status_code == 201 and newer.json()["version"] == 2
    with factory.begin() as db:
        row = db.scalar(select(PromptVersion).where(PromptVersion.version == 1))
        row.text = "mutated"
        with pytest.raises(Exception, match="immutable"):
            db.flush()


@pytest.mark.parametrize(
    "text,variables",
    [
        ("Hello {{person}}", []),
        ("Hello {{person}}", ["other"]),
        ("Hello {{Bad}}", ["Bad"]),
        ("Hello", ["person"]),
    ],
)
def test_prompt_variable_declarations_are_exact(client, text, variables):
    api, key, project_id, factory = client
    response = api.post(
        "/v1/prompts",
        headers=_developer(api, factory, project_id),
        json={"name": "bad", "text": text, "variables": variables},
    )
    assert response.status_code == 422


def test_prompt_diff_label_history_rollback_and_audit(client):
    api, key, project_id, factory = client
    headers = _developer(api, factory, project_id)
    _make_prompt(api, headers, "welcome")
    api.post(
        "/v1/prompts/welcome/versions",
        headers=headers,
        json={"text": "Hi {{person}}", "variables": ["person"]},
    )
    diff = api.get("/v1/prompts/welcome/diff?from=1&to=2", headers=headers).json()
    assert "-Hello {{person}}" in diff["diff"] and diff["hunks"]
    assert (
        api.put(
            "/v1/prompts/welcome/labels/production", headers=headers, json={"version": 1}
        ).status_code
        == 200
    )
    api.put("/v1/prompts/welcome/labels/production", headers=headers, json={"version": 2})
    rolled = api.post("/v1/prompts/welcome/labels/production/rollback", headers=headers)
    assert rolled.json()["version"] == 1
    history = api.get("/v1/prompts/welcome/labels/production/history", headers=headers).json()[
        "items"
    ]
    assert len(history) == 3
    with factory() as db:
        events = db.scalars(
            select(AuditEvent).where(
                AuditEvent.project_id == project_id, AuditEvent.action == "prompt.label_moved"
            )
        ).all()
        assert len(events) == 3


def test_resolve_label_and_version_contract(client):
    api, key, project_id, factory = client
    headers = _headers(key)
    seed_demo_prompts(project_id, factory)
    by_label = api.get("/v1/prompts/support/resolve?label=production", headers=headers).json()
    by_version = api.get("/v1/prompts/support/resolve?version=2", headers=headers).json()
    assert by_label["ref"] == "support@1" and by_label["label"] == "production"
    assert by_version["ref"] == "support@2" and by_version["label"] is None
    assert set(by_label) == {"name", "version", "version_id", "label", "text", "variables", "ref"}


def test_viewer_can_resolve_but_cannot_create_prompt(client):
    api, key, project_id, factory = client
    seed_demo_prompts(project_id, factory)
    viewer, headers = api, _session(api, factory, project_id, "viewer")
    assert (
        viewer.get("/v1/prompts/support/resolve?label=production", headers=headers).status_code
        == 200
    )
    assert (
        viewer.post("/v1/prompts", headers=headers, json={"name": "x", "text": "x"}).status_code
        == 403
    )


def test_preview_three_models_and_requested_judge_calls(client):
    api, key, project_id, factory = client
    load_synthetic(project_id, factory=factory)
    seed_demo_prompts(project_id, factory)
    body = {
        "dataset": "synthetic-500-v1",
        "provider": "mock",
        "prompts": ["support@1", "support:development"],
        "models": ["mock-small", "mock-medium", "mock-large"],
        "judge_rubrics": [{"name": "relevance", "version": "1"}],
    }
    preview = api.post("/v1/experiments/preview", headers=_headers(key), json=body)
    assert preview.status_code == 200, preview.text
    assert preview.json()["cases"] == 500
    assert preview.json()["configurations"] == 6
    assert preview.json()["primary_calls"] == 3000
    assert preview.json()["judge_calls"] == 3000


def test_ollama_experiment_uses_local_adapter_retries_and_hides_answer_key(
    client, evaluation_worker, monkeypatch
):
    api, key, project_id, factory = client
    load_synthetic(project_id, factory=factory)
    seed_demo_prompts(project_id, factory)
    received = []
    attempts = {"n": 0}

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", "0"))))
            received.append(body)
            if body.get("model") == "missing-model":
                self.send_response(404)
                self.end_headers()
                return
            attempts["n"] += 1
            if attempts["n"] == 1:
                self.send_response(503)
                self.end_headers()
                return
            payload = json.dumps(
                {
                    "message": {"content": "local fixture answer", "tool_calls": []},
                    "prompt_eval_count": 17,
                    "eval_count": 5,
                }
            ).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, _format, *args):
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    monkeypatch.setenv("TRACEPILOT_ENABLE_LIVE_PROVIDERS", "true")
    monkeypatch.setenv("TRACEPILOT_OLLAMA_URL", f"http://127.0.0.1:{server.server_port}")
    from tracepilot_api import jobs
    from tracepilot_api.config import get_settings
    from tracepilot_api.routes import prompts_experiments as routes

    get_settings.cache_clear()
    # Keep the real worker out of it: a retry would otherwise race this process for the item.
    monkeypatch.setattr(routes, "dispatch_item", lambda _item_id: None)
    monkeypatch.setattr(jobs, "dispatch_item", lambda _item_id: None)
    try:
        response = api.post(
            "/v1/experiments",
            headers=_headers(key),
            json={
                "dataset": "support-smoke-v1",
                "provider": "ollama",
                "prompts": ["support@1"],
                "models": ["qwen2.5:1.5b"],
            },
        )
        assert response.status_code == 202, response.text
        experiment_id = uuid.UUID(response.json()["id"])
        with factory() as db:
            item_ids = db.scalars(
                select(RunItem.id)
                .join(ExperimentArm, ExperimentArm.run_id == RunItem.run_id)
                .where(ExperimentArm.experiment_id == experiment_id)
                .order_by(RunItem.position)
            ).all()
        assert jobs.execute_item(str(item_ids[0])) == {"retry": True}
        assert jobs.execute_item(str(item_ids[0])) == {"succeeded": True}
        for item_id in item_ids[1:]:
            assert jobs.execute_item(str(item_id)) == {"succeeded": True}
        with factory() as db:
            first = db.get(RunItem, item_ids[0])
            assert first.attempts == 2
            assert first.output["text"] == "local fixture answer"
            assert (first.input_tokens, first.output_tokens) == (17, 5)
            experiment = db.get(Experiment, experiment_id)
            assert experiment.budget_limit is None
            assert experiment.manifest["pricing_snapshot"] == []
        assert received and all(
            "reference_answer" not in json.dumps(body["messages"])
            and "expected_tools" not in json.dumps(body["messages"])
            for body in received
        )
        rejected = api.post(
            "/v1/experiments",
            headers=_headers(key),
            json={
                "dataset": "support-smoke-v1",
                "provider": "ollama",
                "prompts": ["support@1"],
                "models": ["missing-model"],
            },
        )
        assert rejected.status_code == 202, rejected.text
        with factory() as db:
            rejected_id = uuid.UUID(rejected.json()["id"])
            rejected_item_id = db.scalar(
                select(RunItem.id)
                .join(ExperimentArm, ExperimentArm.run_id == RunItem.run_id)
                .where(ExperimentArm.experiment_id == rejected_id)
            )
        assert jobs.execute_item(str(rejected_item_id)) == {"failed": True}
        with factory() as db:
            assert db.get(RunItem, rejected_item_id).error_type == "ProviderRejected"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
        get_settings.cache_clear()


def test_missing_dataset_prompt_and_paid_budget_errors(client):
    api, key, project_id, factory = client
    seed_demo_prompts(project_id, factory)
    base = {"dataset": "absent", "prompts": ["support@1"], "models": ["mock-medium"]}
    assert (
        api.post("/v1/experiments/preview", headers=_headers(key), json=base).json()["error"][
            "code"
        ]
        == "dataset_not_found"
    )
    load_synthetic(project_id, factory=factory)
    base["dataset"] = "support-smoke-v1"
    base["prompts"] = ["missing@1"]
    assert (
        api.post("/v1/experiments/preview", headers=_headers(key), json=base).json()["error"][
            "code"
        ]
        == "prompt_not_found"
    )
    base.update(prompts=["support@1"], provider="openai")
    denied = api.post("/v1/experiments/preview", headers=_headers(key), json=base)
    assert denied.status_code == 402 and denied.json()["error"]["code"] == "budget_required"
    base["spending_limit"] = {"currency": "USD", "amount": "1.00"}
    denied = api.post("/v1/experiments/preview", headers=_headers(key), json=base)
    assert denied.status_code == 402 and denied.json()["error"]["code"] == "unknown_price"


def test_ollama_experiment_routes_are_disabled_without_opt_in(client, monkeypatch):
    api, key, project_id, factory = client
    load_synthetic(project_id, factory=factory)
    seed_demo_prompts(project_id, factory)
    monkeypatch.setenv("TRACEPILOT_ENABLE_LIVE_PROVIDERS", "false")
    from tracepilot_api.config import get_settings

    get_settings.cache_clear()
    try:
        body = {
            "dataset": "support-smoke-v1",
            "provider": "ollama",
            "prompts": ["support@1"],
            "models": ["qwen2.5:1.5b"],
        }
        for path in ("/v1/experiments/preview", "/v1/experiments"):
            response = api.post(path, headers=_headers(key), json=body)
            assert response.status_code == 422
            assert response.json()["error"]["code"] == "provider_unavailable"
    finally:
        get_settings.cache_clear()


def _paid_price(factory, project_id, model="testpaid-fixed"):
    with factory.begin() as db:
        project = db.get(Project, project_id)
        db.add(
            ModelPrice(
                organization_id=project.organization_id,
                provider="testpaid",
                model=model,
                currency="USD",
                input_per_million=Decimal("1"),
                cached_input_per_million=Decimal("0"),
                output_per_million=Decimal("2"),
                effective_from=datetime(2020, 1, 1, tzinfo=UTC),
            )
        )


def _wait_experiment(api, headers, eid, timeout=60):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        state = api.get(f"/v1/experiments/{eid}", headers=headers).json()
        if state["status"] in {"succeeded", "failed", "cancelled"}:
            return state
        time.sleep(0.05)
    raise AssertionError("experiment worker did not finish")


def _paid_experiment(api, key, project_id, factory, model="testpaid-fixed", **extra):
    load_synthetic(project_id, factory=factory)
    seed_demo_prompts(project_id, factory)
    _paid_price(factory, project_id, model)
    payload = {
        "dataset": "support-smoke-v1",
        "provider": "testpaid",
        "prompts": ["support@1"],
        "models": [model],
        "spending_limit": {"currency": "USD", "amount": "1.00"},
        **extra,
    }
    response = api.post("/v1/experiments", headers=_headers(key), json=payload)
    assert response.status_code == 202, response.text
    return response.json()["id"]


def test_paid_experiment_reserves_caps_and_reports_exact_spend(client, evaluation_worker):
    api, key, project_id, factory = client
    load_synthetic(project_id, factory=factory)
    seed_demo_prompts(project_id, factory)
    _paid_price(factory, project_id)
    prompt = "x" * 100
    custom = api.post(
        "/v1/prompts",
        headers=_developer(api, factory, project_id),
        json={"name": "budget", "text": prompt},
    )
    assert custom.status_code == 201, custom.text
    worst = (Decimal(len(prompt)) * 1 + Decimal(20) * 2) / 1_000_000
    payload = {
        "dataset": "support-smoke-v1",
        "provider": "testpaid",
        "prompts": ["budget@1"],
        "models": ["testpaid-fixed"],
        "params": {"max_tokens": 20},
        "spending_limit": {"currency": "USD", "amount": str(worst * 3)},
    }
    created = api.post("/v1/experiments", headers=_headers(key), json=payload)
    assert created.status_code == 202, created.text
    state = _wait_experiment(api, _headers(key), created.json()["id"])
    assert state["budget"]["exhausted"] is True
    assert Decimal(str(state["budget"]["spent"])) == Decimal("0.000420")
    assert Decimal(str(state["budget"]["reserved"])) == 0
    assert state["budget"]["skipped_budget_items"] == 21
    assert state["arms"][0]["succeeded"] == 3
    items = api.get(
        f"/v1/runs/{state['arms'][0]['run_id']}/items",
        headers=_headers(key),
        params={"status": "skipped", "limit": 100},
    )
    assert items.status_code == 200
    assert {item["skip_reason"] for item in items.json()["items"]} == {"budget_exhausted"}
    with factory() as db:
        skipped = db.scalars(
            select(RunItem)
            .join(ExperimentArm, ExperimentArm.run_id == RunItem.run_id)
            .where(
                ExperimentArm.experiment_id == uuid.UUID(created.json()["id"]),
                RunItem.status == "skipped",
            )
        ).all()
        assert len(skipped) == 21
        assert {row.skip_reason for row in skipped} == {"budget_exhausted"}
        reservations = db.scalars(
            select(ExperimentBudgetReservation).where(
                ExperimentBudgetReservation.experiment_id == uuid.UUID(created.json()["id"])
            )
        ).all()
        assert len(reservations) == 3
        assert sum(r.state == "settled" for r in reservations) == 3
        assert sum(r.state == "released" for r in reservations) == 0
    comparison = api.get(
        f"/v1/experiments/{created.json()['id']}/comparison",
        headers=_headers(key),
        params={"baseline": "budget@1|testpaid-fixed", "candidate": "budget@1|testpaid-fixed"},
    )
    assert any("budget was exhausted" in x for x in comparison.json()["missing_evidence"])


@pytest.mark.parametrize(
    ("model", "expected_spent"),
    [
        ("testpaid-flaky-usage", Decimal("0.006720")),
        ("testpaid-flaky-no-usage", Decimal("0.003360")),
    ],
)
def test_paid_retries_charge_only_billed_attempts(client, evaluation_worker, model, expected_spent):
    api, key, project_id, factory = client
    load_synthetic(project_id, factory=factory)
    seed_demo_prompts(project_id, factory)
    _paid_price(factory, project_id, model)
    created = api.post(
        "/v1/experiments",
        headers=_headers(key),
        json={
            "dataset": "support-smoke-v1",
            "provider": "testpaid",
            "prompts": ["support@1"],
            "models": [model],
            "spending_limit": {"currency": "USD", "amount": "1.00"},
        },
    )
    assert created.status_code == 202, created.text
    state = _wait_experiment(api, _headers(key), created.json()["id"])
    assert Decimal(str(state["budget"]["spent"])) == expected_spent
    assert Decimal(str(state["budget"]["reserved"])) == 0


def test_simulated_judge_is_free_and_free_mock_has_no_reservations(client, evaluation_worker):
    api, key, project_id, factory = client
    load_synthetic(project_id, factory=factory)
    seed_demo_prompts(project_id, factory)
    created = api.post(
        "/v1/experiments",
        headers=_headers(key),
        json={
            "dataset": "support-smoke-v1",
            "prompts": ["support@1"],
            "judge_rubrics": [{"name": "relevance", "version": "1"}],
        },
    )
    assert created.status_code == 202, created.text
    _wait_experiment(api, _headers(key), created.json()["id"])
    with factory() as db:
        assert db.scalar(select(func.count()).select_from(ExperimentBudgetReservation)) == 0


def test_budget_reservation_lock_and_stale_recovery(client, monkeypatch):
    # No worker: it would spend the same budget concurrently and make the race nondeterministic.
    import threading

    from tracepilot_api import jobs
    from tracepilot_api.jobs import recover_stalled, reserve_experiment_call

    api, key, project_id, factory = client
    monkeypatch.setattr(jobs, "_factory", factory)
    eid = _paid_experiment(
        api, key, project_id, factory, spending_limit={"currency": "USD", "amount": "0.001000"}
    )
    with factory() as db:
        exp = db.get(Experiment, uuid.UUID(eid))
        item_ids = list(
            db.scalars(
                select(RunItem)
                .join(ExperimentArm, ExperimentArm.run_id == RunItem.run_id)
                .where(ExperimentArm.experiment_id == exp.id)
                .limit(2)
            )
        )
    outcomes = []
    barrier = threading.Barrier(2)

    def reserve(item):
        barrier.wait()
        outcomes.append(reserve_experiment_call(eid, item.id, 99, "judge", Decimal("0.000800")))

    threads = [threading.Thread(target=reserve, args=(item,)) for item in item_ids]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sorted(outcomes) == [False, True]
    with factory.begin() as db:
        row = db.scalar(
            select(ExperimentBudgetReservation).where(
                ExperimentBudgetReservation.experiment_id == uuid.UUID(eid),
                ExperimentBudgetReservation.attempt == 99,
            )
        )
        row.created_at = datetime.now(UTC) - timedelta(minutes=10)
        item = db.get(RunItem, row.run_item_id)
        item.status, item.lease_expires_at = "running", datetime.now(UTC) - timedelta(minutes=1)
    recover_stalled()
    with factory() as db:
        exp = db.get(Experiment, uuid.UUID(eid))
        row = db.scalar(
            select(ExperimentBudgetReservation).where(
                ExperimentBudgetReservation.experiment_id == exp.id,
                ExperimentBudgetReservation.attempt == 99,
            )
        )
        assert row.state == "released"
        assert exp.budget_reserved == Decimal("0.000000")


def test_experiment_manifest_and_comparison_quality(client, evaluation_worker):
    api, key, project_id, factory = client
    load_synthetic(project_id, factory=factory)
    seed_demo_prompts(project_id, factory)
    headers = _headers(key)
    body = {
        "dataset": "support-smoke-v1",
        "prompts": ["support@1", "support@2"],
        "models": ["mock-support-v2"],
        "seed": 1234,
    }
    created = api.post("/v1/experiments", headers=headers, json=body)
    assert created.status_code == 202, created.text
    eid = created.json()["id"]
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        state = api.get(f"/v1/experiments/{eid}", headers=headers).json()
        if state["status"] in {"succeeded", "failed"}:
            break
        time.sleep(0.05)
    assert state["status"] == "succeeded"
    assert len(state["manifest"]["prompts"]) == 2
    assert state["manifest"]["dataset_snapshot_id"]
    assert state["manifest"]["prompts"][0]["text_sha256"]
    comparison = api.get(
        f"/v1/experiments/{eid}/comparison",
        headers=headers,
        params={"baseline": "support@1|mock-support-v2", "candidate": "support@2|mock-support-v2"},
    )
    assert comparison.status_code == 200, comparison.text
    pair = comparison.json()["pair"]
    assert pair["matched"] == 24 and pair["quality_delta"] is not None
    for arm in comparison.json()["arms"]:
        assert arm["metrics"]["task_completion"] >= 0.9
        assert arm["metrics"]["error_rate"] <= 0.05
        assert arm["metrics"]["latency_p95_ms"] <= 3000
    assert pair["quality_delta"] >= -0.02


def test_weaker_prompt_reports_regressions_and_quality_drop(client, evaluation_worker):
    api, key, project_id, factory = client
    load_synthetic(project_id, factory=factory)
    seed_demo_prompts(project_id, factory)
    headers = _headers(key)
    response = api.post(
        "/v1/experiments",
        headers=headers,
        json={
            "dataset": "support-smoke-v1",
            "prompts": ["support@1", "support@3"],
            "models": ["mock-support-v1"],
        },
    )
    assert response.status_code == 202, response.text
    eid = response.json()["id"]
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        state = api.get(f"/v1/experiments/{eid}", headers=headers).json()
        if state["status"] in {"succeeded", "failed"}:
            break
        time.sleep(0.05)
    result = api.get(
        f"/v1/experiments/{eid}/comparison",
        headers=headers,
        params={"baseline": "support@1|mock-support-v1", "candidate": "support@3|mock-support-v1"},
    ).json()
    assert result["pair"]["regressed_case_ids"]
    assert result["pair"]["quality_delta"] < 0


def test_rerun_reuses_frozen_prompt_and_dataset_and_reproduces_scores(client, evaluation_worker):
    api, key, project_id, factory = client
    load_synthetic(project_id, factory=factory)
    seed_demo_prompts(project_id, factory)
    headers = _headers(key)
    created = api.post(
        "/v1/experiments",
        headers=headers,
        json={
            "dataset": "support-smoke-v1",
            "prompts": ["support@1"],
            "models": ["mock-support-v2"],
            "seed": 99,
        },
    ).json()

    def wait(experiment_id):
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            value = api.get(f"/v1/experiments/{experiment_id}", headers=headers).json()
            if value["status"] in {"succeeded", "failed"}:
                return value
            time.sleep(0.05)
        pytest.fail("experiment did not finish")

    first = wait(created["id"])
    second_created = api.post(f"/v1/experiments/{created['id']}/rerun", headers=headers)
    assert second_created.status_code == 202
    second = wait(second_created.json()["id"])
    assert first["manifest"]["dataset_snapshot_id"] == second["manifest"]["dataset_snapshot_id"]
    assert first["manifest"]["prompts"] == second["manifest"]["prompts"]
    comparison_args = {
        "baseline": "support@1|mock-support-v2",
        "candidate": "support@1|mock-support-v2",
    }
    scores = []
    for experiment_id in (created["id"], second_created.json()["id"]):
        payload = api.get(
            f"/v1/experiments/{experiment_id}/comparison", headers=headers, params=comparison_args
        ).json()
        scores.append(payload["arms"][0]["metrics"]["quality_mean"])
    assert scores[0] == scores[1]


def test_experiment_export_and_isolation(client, evaluation_worker):
    api, key, project_id, factory = client
    load_synthetic(project_id, factory=factory)
    seed_demo_prompts(project_id, factory)
    headers = _headers(key)
    created = api.post(
        "/v1/experiments",
        headers=headers,
        json={"dataset": "support-smoke-v1", "prompts": ["support@1"], "models": ["mock-medium"]},
    ).json()
    with factory() as db:
        arm = db.scalar(
            select(ExperimentArm).where(ExperimentArm.experiment_id == uuid.UUID(created["id"]))
        )
        # Formula-like synthetic external IDs are escaped by the CSV encoder.
        item = db.scalar(select(RunItem).where(RunItem.run_id == arm.run_id))
        item.external_id = "=cmd"
        db.commit()
    csv_response = api.get(f"/v1/experiments/{created['id']}/export.csv", headers=headers)
    assert csv_response.status_code == 200
    assert "'=cmd" in csv_response.text
    exported = api.get(f"/v1/experiments/{created['id']}/export.json", headers=headers).json()
    ids = [row["external_id"] for row in exported["items"]]
    assert ids and len(ids) == len(set(ids))
    other_key = None
    with factory.begin() as db:
        from tracepilot_api.models import ApiKey, Organization, Project
        from tracepilot_api.security import issue_key

        org = Organization(name="other experiment tenant")
        db.add(org)
        db.flush()
        other = Project(name="other", organization_id=org.id)
        db.add(other)
        db.flush()
        raw, dig = issue_key()
        db.add(
            ApiKey(project_id=other.id, key_digest=dig, scopes=["traces:read", "evaluations:run"])
        )
        other_key = raw
    assert (
        api.get(f"/v1/experiments/{created['id']}", headers=_headers(other_key)).status_code == 404
    )


def test_comparison_uses_only_matching_case_ids(client, evaluation_worker):
    api, key, project_id, factory = client
    load_synthetic(project_id, factory=factory)
    seed_demo_prompts(project_id, factory)
    headers = _headers(key)
    created = api.post(
        "/v1/experiments",
        headers=headers,
        json={
            "dataset": "support-smoke-v1",
            "prompts": ["support@1", "support@2"],
            "models": ["mock-support-v2"],
        },
    ).json()
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        state = api.get(f"/v1/experiments/{created['id']}", headers=headers).json()
        if state["status"] == "succeeded":
            break
        time.sleep(0.05)
    with factory.begin() as db:
        arms = db.scalars(
            select(ExperimentArm).where(ExperimentArm.experiment_id == uuid.UUID(created["id"]))
        ).all()
        item = db.scalar(
            select(RunItem)
            .where(RunItem.run_id == arms[1].run_id)
            .order_by(RunItem.position)
            .limit(1)
        )
        item.external_id = "unmatched-candidate-case"
    comparison = api.get(
        f"/v1/experiments/{created['id']}/comparison",
        headers=headers,
        params={"baseline": "support@1|mock-support-v2", "candidate": "support@2|mock-support-v2"},
    ).json()
    assert comparison["pair"]["matched"] == 23
    assert comparison["pair"]["unmatched_baseline"] == 1
    assert comparison["pair"]["unmatched_candidate"] == 1


@pytest.mark.slow
def test_slow_three_thousand_real_worker_items(client, evaluation_worker):
    api, key, project_id, factory = client
    load_synthetic(project_id, factory=factory)
    seed_demo_prompts(project_id, factory)
    headers = _headers(key)
    response = api.post(
        "/v1/experiments",
        headers=headers,
        json={
            "dataset": "synthetic-500-v1",
            "prompts": ["support@1", "support@2"],
            "models": ["mock-small", "mock-medium", "mock-large"],
        },
    )
    assert response.status_code == 202, response.text
    eid = response.json()["id"]
    deadline = time.monotonic() + 600
    while time.monotonic() < deadline:
        state = api.get(f"/v1/experiments/{eid}", headers=headers).json()
        if state["status"] in {"succeeded", "failed"}:
            break
        time.sleep(0.25)
    assert state["status"] == "succeeded"
    with factory() as db:
        count = db.scalar(
            select(func.count())
            .select_from(RunItem)
            .join(ExperimentArm, ExperimentArm.run_id == RunItem.run_id)
            .where(ExperimentArm.experiment_id == uuid.UUID(eid), RunItem.status == "succeeded")
        )
        failures = db.execute(
            select(RunItem.status, RunItem.error_type, RunItem.attempts)
            .join(ExperimentArm, ExperimentArm.run_id == RunItem.run_id)
            .where(ExperimentArm.experiment_id == uuid.UUID(eid))
            .where(RunItem.status != "succeeded")
        ).all()
        assert count == 3000, failures


def test_cancelling_a_queued_experiment_closes_it(client, monkeypatch):
    api, key, project_id, factory = client
    load_synthetic(project_id, factory=factory)
    seed_demo_prompts(project_id, factory)
    from tracepilot_api.routes import prompts_experiments as routes

    monkeypatch.setattr(routes, "dispatch_item", lambda _item_id: None)
    created = api.post(
        "/v1/experiments",
        headers=_headers(key),
        json={"dataset": "support-smoke-v1", "prompts": ["support@1", "support@2"]},
    )
    assert created.status_code == 202, created.text
    cancelled = api.post(
        f"/v1/experiments/{created.json()['id']}/cancel", headers=_headers(key)
    ).json()
    assert cancelled["status"] == "cancelled"
    assert [arm["cancelled"] for arm in cancelled["arms"]] == [24, 24]


def test_cli_request_body_with_null_optionals_is_accepted(client):
    """The CLI sends null for evaluators/judge_rubrics/spending_limit; the API must accept it."""
    api, key, project_id, factory = client
    seed_demo_prompts(project_id, factory)
    load_synthetic(project_id, factory=factory)
    body = {
        "name": None,
        "dataset": "support-smoke-v1",
        "provider": "mock",
        "models": ["mock-support-v1"],
        "prompts": ["support-v1", "support-v2"],
        "baseline": {"prompt": "support-v1", "model": "mock-support-v1"},
        "evaluators": None,
        "judge_rubrics": None,
        "seed": 1234,
        "spending_limit": None,
        "source": "cli",
    }
    response = api.post("/v1/experiments/preview", headers=_headers(key), json=body)
    assert response.status_code == 200, response.text
    assert response.json()["judge_calls"] == 0
