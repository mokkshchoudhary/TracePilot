import secrets
import time
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import func, select

from tracepilot_api.datasets import load_synthetic
from tracepilot_api.models import (
    AuditEvent,
    AuthSession,
    ExperimentArm,
    Membership,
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
        assert count == 3000
