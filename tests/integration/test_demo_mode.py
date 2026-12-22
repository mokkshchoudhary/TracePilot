import hashlib
import secrets
import uuid
from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient
from sqlalchemy import select

from tracepilot_api.config import Settings
from tracepilot_api.db import get_db
from tracepilot_api.main import create_app
from tracepilot_api.models import AuthSession, Membership, Organization, Project, User
from tracepilot_api.security import digest, issue_key


def _session(factory, user, *, demo=False):
    raw, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    with factory.begin() as db:
        db.add(
            AuthSession(
                user_id=user,
                token_digest=digest(raw),
                csrf_digest=digest(csrf),
                expires_at=datetime.now(UTC) + timedelta(hours=1),
                absolute_expires_at=datetime.now(UTC) + timedelta(days=1),
                is_demo=demo,
            )
        )
    return raw, csrf


def test_demo_mode_access_and_every_mutation_is_blocked(client, database_url, monkeypatch):
    _, _, _, factory = client
    import tracepilot_api.seed as seed

    monkeypatch.setattr(seed, "make_session_factory", lambda: factory)
    seed.main(["--demo"])
    app = create_app(
        Settings(database_url=database_url, tracepilot_mode="demo", metrics_enabled=False)
    )

    def override():
        with factory() as db:
            yield db

    app.dependency_overrides[get_db] = override
    from tracepilot_api.scheduler import Scheduler

    assert Scheduler(factory=factory, settings=app.state.settings).evaluate_once() == 0
    with factory.begin() as db:
        demo_project = db.scalar(
            select(Project).where(Project.name == "Synthetic demo", Project.is_demo.is_(True))
        )
        private_org = Organization(name="another private organization")
        db.add(private_org)
        db.flush()
        owner = User(email="owner@example.invalid", display_name="Owner", password_hash="unused")
        private_project = Project(name="private", organization_id=private_org.id)
        db.add_all([owner, private_project])
        db.flush()
        db.add(Membership(organization_id=private_org.id, user_id=owner.id, role="owner"))
        raw_key, key_hash = issue_key()
        from tracepilot_api.models import ApiKey

        db.add(
            ApiKey(
                project_id=private_project.id,
                key_digest=key_hash,
                scopes=["traces:write", "traces:read"],
            )
        )
        owner_id, private_project_id = owner.id, private_project.id
        demo_project_id = demo_project.id
    owner_session, owner_csrf = _session(factory, owner_id)
    with TestClient(app, base_url="http://127.0.0.1") as c:
        status = c.get("/v1/auth/status")
        assert status.json()["demo_mode"] is True
        logged = c.post("/v1/auth/demo")
        assert logged.status_code == 200
        with factory() as db:
            session = db.scalar(
                select(AuthSession).where(
                    AuthSession.token_digest == digest(c.cookies.get("tp_session"))
                )
            )
            assert session is not None and session.is_demo
            assert db.get(User, session.user_id).email == "demo-viewer@example.invalid"
        assert (
            c.get("/v1/traces", headers={"X-TracePilot-Project": str(demo_project_id)}).status_code
            == 200
        )
        for path in (
            "/v1/analytics/overview",
            "/v1/datasets",
            "/v1/runs",
            "/v1/prompts",
            "/v1/experiments",
            "/v1/incidents",
        ):
            assert (
                c.get(path, headers={"X-TracePilot-Project": str(demo_project_id)}).status_code
                == 200
            ), path
        demo_headers = {"X-TracePilot-Project": str(demo_project_id)}
        experiment = c.get("/v1/experiments", headers=demo_headers).json()["items"][0]
        assert experiment["status"] == "succeeded"
        assert [arm["arm"] for arm in experiment["arms"]] == [
            "support-v1|mock-support-v2",
            "support-v3|mock-support-v2",
        ]
        comparison = c.get(
            f"/v1/experiments/{experiment['id']}/comparison",
            params={
                "baseline": "support-v1|mock-support-v2",
                "candidate": "support-v3|mock-support-v2",
            },
            headers=demo_headers,
        ).json()
        assert comparison["pair"]["matched_cases"] == 24
        assert comparison["pair"]["regressed_case_ids"]
        assert comparison["missing_evidence"] == []
        assert c.get("/v1/projects").status_code == 200
        assert (
            c.get(
                "/v1/traces", headers={"X-TracePilot-Project": str(private_project_id)}
            ).status_code
            == 404
        )
        assert c.post("/v1/auth/setup", json={}).json()["error"]["code"] == "demo_read_only"

        from tracepilot_api.models import LoginAttempt

        ip_digest = hashlib.sha256(b"testclient").hexdigest()
        with factory.begin() as db:
            db.add_all(
                [
                    LoginAttempt(
                        subject_digest=hashlib.sha256(str(index).encode()).hexdigest(),
                        ip_digest=ip_digest,
                        succeeded=True,
                    )
                    for index in range(30)
                ]
            )
        limited = c.post("/v1/auth/demo")
        assert limited.status_code == 429
        assert limited.json()["error"]["code"] == "rate_limited"

        mutation_routes = []
        routes = list(app.routes)
        while routes:
            route = routes.pop()
            routes.extend(getattr(route, "routes", []))
            routes.extend(getattr(getattr(route, "original_router", None), "routes", []))
            if not getattr(route, "path", "").startswith("/v1"):
                continue
            for method in getattr(route, "methods", set()) & {"POST", "PUT", "PATCH", "DELETE"}:
                if route.path in {
                    "/v1/auth/demo",
                    "/v1/auth/login",
                    "/v1/auth/logout",
                    "/v1/auth/setup",
                }:
                    continue
                mutation_routes.append((method, route.path))
        assert mutation_routes
        for method, path in mutation_routes:
            for kwargs in (
                {"cookies": {"tp_session": c.cookies.get("tp_session")}},
                {"cookies": {"tp_session": owner_session}, "headers": {"X-CSRF-Token": owner_csrf}},
                {"headers": {"Authorization": f"Bearer {raw_key}"}},
            ):
                url = path
                for placeholder in (
                    "project_id",
                    "organization_id",
                    "user_id",
                    "key_id",
                    "invitation_id",
                    "dataset_id",
                    "run_id",
                    "item_id",
                    "prompt_id",
                    "experiment_id",
                    "rule_id",
                    "incident_id",
                    "trace_id",
                    "session_id",
                    "snapshot_id",
                    "replay_id",
                    "label",
                ):
                    url = url.replace("{" + placeholder + "}", str(uuid.uuid4()))
                response = c.request(method, url, **kwargs)
                assert response.status_code == 403, (method, path, response.text)
                assert response.json()["error"]["code"] == "demo_read_only"


def test_seed_demo_is_idempotent_and_private_mode_unchanged(client, database_url, monkeypatch):
    _, key, project_id, factory = client
    import tracepilot_api.seed as seed

    monkeypatch.setattr(seed, "make_session_factory", lambda: factory)
    seed.main(["--demo"])
    seed.main(["--demo"])
    from tracepilot_api.models import AlertRule, EvaluationRun, Experiment, Incident, RunResult

    with factory() as db:
        demo_project = db.scalar(
            select(Project).where(Project.name == "Synthetic demo", Project.is_demo.is_(True))
        )
        project_id = demo_project.id
        assert db.scalar(select(EvaluationRun.id).where(EvaluationRun.project_id == project_id))
        assert db.scalar(select(RunResult.id).where(RunResult.project_id == project_id))
        assert db.scalar(select(Experiment.id).where(Experiment.project_id == project_id))
        rule = db.scalar(select(AlertRule).where(AlertRule.project_id == project_id))
        assert db.scalar(
            select(Incident.id).where(
                Incident.project_id == project_id,
                Incident.rule_id == rule.id,
                Incident.status == "resolved",
            )
        )
    private = create_app(
        Settings(database_url=database_url, tracepilot_mode="private", metrics_enabled=False)
    )

    def override():
        with factory() as db:
            yield db

    private.dependency_overrides[get_db] = override
    with TestClient(private) as c:
        assert c.get("/v1/auth/status").json()["demo_mode"] is False
        assert c.post("/v1/auth/demo").status_code == 404
        now = datetime.now(UTC)
        payload = {
            "trace_id": "abcdef0123456789abcdef0123456789",
            "environment": "test",
            "spans": [
                {
                    "span_id": "abcdef0123456789",
                    "parent_span_id": None,
                    "name": "private.write.check",
                    "kind": "internal",
                    "started_at": now.isoformat(),
                    "ended_at": (now + timedelta(milliseconds=1)).isoformat(),
                    "status": "ok",
                }
            ],
        }
        response = c.post("/v1/traces", headers={"Authorization": f"Bearer {key}"}, json=payload)
        assert response.status_code == 201
