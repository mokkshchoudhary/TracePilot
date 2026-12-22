import secrets
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
from sqlalchemy import func, select

from tracepilot_api.config import Settings
from tracepilot_api.models import (
    AlertEvaluation,
    AlertRule,
    ApiKey,
    AuditEvent,
    AuthSession,
    EvaluationRun,
    Incident,
    Membership,
    ModelPrice,
    Notification,
    Organization,
    Project,
    RunItem,
    RunResult,
    SchedulerState,
    Span,
    Trace,
    User,
)
from tracepilot_api.scheduler import Scheduler
from tracepilot_api.security import digest, issue_key
from tracepilot_api.services.alerts import evaluate_rule, metric_value
from tracepilot_api.services.webhooks import deliver_pending, signature

NOW = datetime(2026, 12, 20, 12, 0, tzinfo=UTC)


def _project(factory, name="alerts"):
    with factory.begin() as db:
        org = Organization(name=name)
        db.add(org)
        db.flush()
        project = Project(name=name, organization_id=org.id)
        db.add(project)
        db.flush()
        return project.id, org.id


def _rule(factory, project_id, metric="error_rate", **overrides):
    with factory.begin() as db:
        values = {
            "name": "test rule",
            "metric": metric,
            "comparator": "gt",
            "threshold": Decimal("20"),
            "window_minutes": 60,
            "min_samples": 1,
            "cooldown_minutes": 0,
        }
        values.update(overrides)
        rule = AlertRule(
            project_id=project_id,
            **values,
        )
        db.add(rule)
        db.flush()
        return rule.id


def _traces(factory, project_id, *, status="ok", count=2, environment="test", duration=1000):
    with factory.begin() as db:
        for i in range(count):
            trace_id = f"{i + 1:032x}"
            started = NOW - timedelta(minutes=2) + timedelta(milliseconds=i)
            db.add(
                Trace(
                    project_id=project_id,
                    trace_id=trace_id,
                    environment=environment,
                    name="root",
                    started_at=started,
                    ended_at=started + timedelta(milliseconds=duration),
                    status=status if i == 0 else "ok",
                    payload_digest="x" * 64,
                    span_count=1,
                )
            )


def test_overlapping_breaches_and_concurrent_ticks_deduplicate(client):
    _, _, project_id, factory = client
    _traces(factory, project_id, status="error")
    rule_id = _rule(factory, project_id)
    barrier = threading.Barrier(2)

    def tick():
        barrier.wait()
        with factory() as db:
            evaluate_rule(db, db.get(AlertRule, rule_id), NOW)
            db.commit()

    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(lambda _: tick(), range(2)))
    with factory() as db:
        evaluate_rule(db, db.get(AlertRule, rule_id), NOW + timedelta(seconds=30))
        db.commit()
        assert (
            db.scalar(
                select(func.count()).select_from(Incident).where(Incident.project_id == project_id)
            )
            == 1
        )
        assert (
            db.scalar(
                select(func.count())
                .select_from(Notification)
                .where(Notification.project_id == project_id, Notification.kind == "app")
            )
            == 1
        )
        incident = db.scalar(select(Incident).where(Incident.project_id == project_id))
        assert incident.breach_count == 3


def test_recovery_resolves_and_later_breach_reopens_after_cooldown(client):
    _, _, project_id, factory = client
    _traces(factory, project_id, status="error")
    rule_id = _rule(factory, project_id, cooldown_minutes=5)
    with factory() as db:
        rule = db.get(AlertRule, rule_id)
        evaluate_rule(db, rule, NOW)
        db.commit()
        db.query(Trace).filter(Trace.project_id == project_id).delete()
        db.add(
            Trace(
                project_id=project_id,
                trace_id="f" * 32,
                environment="test",
                name="ok",
                started_at=NOW,
                ended_at=NOW + timedelta(milliseconds=1),
                status="ok",
                payload_digest="y" * 64,
                span_count=1,
            )
        )
        evaluate_rule(db, rule, NOW + timedelta(minutes=1))
        db.commit()
        first = db.scalar(select(Incident).where(Incident.project_id == project_id))
        assert first.status == "resolved" and first.resolved_reason == "recovered"
        assert (
            db.scalar(
                select(func.count())
                .select_from(Notification)
                .where(Notification.event == "resolved")
            )
            == 1
        )
        db.add(
            Trace(
                project_id=project_id,
                trace_id="e" * 32,
                environment="test",
                name="bad",
                started_at=NOW + timedelta(minutes=7),
                ended_at=NOW + timedelta(minutes=7, seconds=1),
                status="error",
                payload_digest="z" * 64,
                span_count=1,
            )
        )
        evaluate_rule(db, rule, NOW + timedelta(minutes=8))
        db.commit()
        rows = db.scalars(
            select(Incident).where(Incident.project_id == project_id).order_by(Incident.opened_at)
        ).all()
        assert len(rows) == 2 and rows[1].previous_incident_id == rows[0].id
        assert (
            db.scalar(
                select(Notification.event).where(
                    Notification.incident_id == rows[1].id, Notification.kind == "app"
                )
            )
            == "reopened"
        )


def test_cooldown_suppresses_flapping(client):
    _, _, project_id, factory = client
    _traces(factory, project_id, status="error")
    rule_id = _rule(factory, project_id, cooldown_minutes=20)
    with factory() as db:
        rule = db.get(AlertRule, rule_id)
        evaluate_rule(db, rule, NOW)
        incident = db.scalar(select(Incident).where(Incident.project_id == project_id))
        incident.status = "resolved"
        incident.resolved_at = NOW
        incident.resolved_reason = "manual"
        db.commit()
        evaluate_rule(db, rule, NOW + timedelta(minutes=1))
        db.commit()
        assert (
            db.scalar(
                select(func.count()).select_from(Incident).where(Incident.project_id == project_id)
            )
            == 1
        )


def test_min_samples_and_mute_do_not_change_incident_state(client):
    _, _, project_id, factory = client
    _traces(factory, project_id, status="error", count=1)
    rule_id = _rule(factory, project_id, min_samples=2)
    with factory() as db:
        rule = db.get(AlertRule, rule_id)
        eval1 = evaluate_rule(db, rule, NOW)
        assert eval1.outcome == "insufficient_samples"
        rule.min_samples = 1
        rule.muted_until = NOW + timedelta(hours=1)
        eval2 = evaluate_rule(db, rule, NOW + timedelta(seconds=1))
        db.commit()
        assert eval2.outcome == "muted"
        assert (
            db.scalar(
                select(func.count()).select_from(Incident).where(Incident.project_id == project_id)
            )
            == 0
        )


@pytest.mark.parametrize(
    ("metric", "threshold", "expected"),
    [
        ("error_rate", Decimal("50"), Decimal("50.000000")),
        ("latency_p95", Decimal("1"), Decimal("1000.0")),
    ],
)
def test_trace_metric_sql_computes_error_rate_and_latency(client, metric, threshold, expected):
    _, _, project_id, factory = client
    _traces(factory, project_id, status="error", count=2, duration=1000)
    rule_id = _rule(factory, project_id, metric=metric, threshold=threshold)
    with factory() as db:
        value, samples = metric_value(db, db.get(AlertRule, rule_id), NOW - timedelta(hours=1), NOW)
    assert value == expected and samples == 2


def test_repeated_tool_calls_count_qualifying_traces(client):
    _, _, project_id, factory = client
    with factory.begin() as db:
        db.add(
            Trace(
                project_id=project_id,
                trace_id="1" * 32,
                environment="test",
                name="root",
                started_at=NOW - timedelta(minutes=1),
                ended_at=NOW,
                status="ok",
                payload_digest="x" * 64,
                span_count=4,
            )
        )
        db.flush()
        for index in range(3):
            db.add(
                Span(
                    project_id=project_id,
                    trace_id="1" * 32,
                    span_id=f"{index + 1:016x}",
                    parent_span_id="a" * 16,
                    name="lookup",
                    kind="tool",
                    started_at=NOW - timedelta(seconds=5),
                    ended_at=NOW,
                    status="ok",
                )
            )
    rule_id = _rule(factory, project_id, metric="repeated_tool_calls", threshold=Decimal("0"))
    with factory() as db:
        assert metric_value(db, db.get(AlertRule, rule_id), NOW - timedelta(hours=1), NOW) == (
            Decimal(1),
            1,
        )


def test_daily_spend_uses_decimal_price_and_ignores_unpriced(client):
    _, _, project_id, factory = client
    with factory.begin() as db:
        db.add(
            Trace(
                project_id=project_id,
                trace_id="a" * 32,
                environment="test",
                name="root",
                started_at=NOW - timedelta(minutes=1),
                ended_at=NOW,
                status="ok",
                payload_digest="x" * 64,
                span_count=2,
            )
        )
        db.flush()
        for idx, model in enumerate(("priced", "unknown")):
            db.add(
                Span(
                    project_id=project_id,
                    trace_id="a" * 32,
                    span_id=f"{idx + 1:016x}",
                    parent_span_id="b" * 16,
                    name="call",
                    kind="llm",
                    started_at=NOW - timedelta(seconds=1),
                    ended_at=NOW,
                    status="ok",
                    provider="mock",
                    model=model,
                    input_tokens=1000,
                    output_tokens=1000,
                )
            )
        db.add(
            ModelPrice(
                provider="mock",
                model="priced",
                currency="USD",
                input_per_million=Decimal("1"),
                cached_input_per_million=Decimal("0"),
                output_per_million=Decimal("2"),
                effective_from=NOW - timedelta(days=1),
            )
        )
    rule_id = _rule(factory, project_id, metric="daily_spend", threshold=Decimal("0"))
    with factory() as db:
        value, samples = metric_value(db, db.get(AlertRule, rule_id), NOW - timedelta(days=1), NOW)
    assert value == Decimal("0.003000") and samples == 2


def test_evaluation_quality_uses_finished_run_results(client):
    _, _, project_id, factory = client
    with factory.begin() as db:
        from tracepilot_api.models import Dataset, DatasetSnapshot

        dataset = Dataset(project_id=project_id, name="quality")
        db.add(dataset)
        db.flush()
        snapshot = DatasetSnapshot(
            project_id=project_id,
            dataset_id=dataset.id,
            version=1,
            name="v1",
            case_count=1,
            content_digest="a" * 64,
        )
        db.add(snapshot)
        db.flush()
        run = EvaluationRun(
            project_id=project_id,
            snapshot_id=snapshot.id,
            name="quality",
            config={},
            config_digest="b" * 64,
            status="succeeded",
            total_cases=1,
            finished_at=NOW - timedelta(minutes=1),
        )
        db.add(run)
        db.flush()
        item = RunItem(
            project_id=project_id,
            run_id=run.id,
            position=0,
            external_id="case",
            content={},
            status="succeeded",
            finished_at=NOW - timedelta(minutes=1),
        )
        db.add(item)
        db.flush()
        db.add(
            RunResult(
                project_id=project_id,
                run_item_id=item.id,
                kind="evaluator",
                name="quality",
                version="1",
                result_key="c" * 64,
                score=Decimal("0.75"),
                passed=True,
                skipped=False,
            )
        )
    rule_id = _rule(
        factory, project_id, metric="evaluation_quality", comparator="lt", threshold=Decimal("0.8")
    )
    with factory() as db:
        assert metric_value(db, db.get(AlertRule, rule_id), NOW - timedelta(hours=1), NOW) == (
            Decimal("0.750000"),
            1,
        )


def test_scheduler_state_persists_across_new_process_object(client):
    _, _, project_id, factory = client
    _rule(factory, project_id)
    scheduler1 = Scheduler(factory=factory, settings=Settings())
    assert scheduler1.evaluate_once(NOW) == 1
    scheduler2 = Scheduler(factory=factory, settings=Settings())
    assert scheduler2.evaluate_once(NOW + timedelta(seconds=30)) == 1
    with factory() as db:
        assert (
            db.scalar(
                select(func.count())
                .select_from(AlertEvaluation)
                .where(AlertEvaluation.project_id == project_id)
            )
            == 2
        )
        assert db.get(SchedulerState, "leader").value["last_tick"].startswith("2026-12-20T12:00:30")


def test_advisory_lock_only_has_one_scheduler_leader(client):
    _, _, _, factory = client
    first = Scheduler(factory=factory, settings=Settings())
    second = Scheduler(factory=factory, settings=Settings())
    with factory.kw["bind"].connect() as conn1, factory.kw["bind"].connect() as conn2:
        assert first.acquire_lock(conn1) is True
        assert second.acquire_lock(conn2) is False
        conn1.execute(
            __import__("sqlalchemy").text("SELECT pg_advisory_unlock(:lock_id)"),
            {"lock_id": 734221706},
        )


def _owner_session(factory, org_id, project_id, role="owner"):
    token, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    with factory.begin() as db:
        user = User(
            email=f"{uuid.uuid4().hex}@example.test", display_name="Owner", password_hash="unused"
        )
        db.add(user)
        db.flush()
        db.add(Membership(organization_id=org_id, user_id=user.id, role=role))
        db.add(
            AuthSession(
                user_id=user.id,
                token_digest=digest(token),
                csrf_digest=digest(csrf),
                expires_at=datetime.now(UTC) + timedelta(days=1),
                absolute_expires_at=datetime.now(UTC) + timedelta(days=2),
            )
        )
    return token, csrf


def test_alert_api_audit_acknowledge_resolve_and_viewer_denial(client):
    c, _, project_id, factory = client
    project_id, org_id = _project(factory, "api-alert")
    owner, csrf = _owner_session(factory, org_id, project_id)
    c.cookies.set("tp_session", owner)
    headers = {"X-TracePilot-Project": str(project_id), "X-CSRF-Token": csrf}
    created = c.post(
        "/v1/alerts",
        headers=headers,
        json={"name": "errors", "metric": "error_rate", "comparator": "gt", "threshold": 5},
    )
    assert created.status_code == 201, created.text
    viewer_project, viewer_org = _project(factory, "viewer-alert")
    viewer, viewer_csrf = _owner_session(factory, viewer_org, viewer_project, role="viewer")
    c.cookies.set("tp_session", viewer)
    assert (
        c.post(
            "/v1/alerts",
            headers={"X-TracePilot-Project": str(viewer_project), "X-CSRF-Token": viewer_csrf},
            json={"name": "no", "metric": "error_rate", "comparator": "gt", "threshold": 2},
        ).status_code
        == 403
    )
    c.cookies.set("tp_session", owner)
    with factory.begin() as db:
        incident = Incident(
            project_id=project_id,
            rule_id=uuid.UUID(created.json()["id"]),
            opened_at=NOW,
            status="open",
            last_value=Decimal("10"),
            peak_value=Decimal("10"),
        )
        db.add(incident)
        db.flush()
        incident_id = incident.id
    assert c.post(f"/v1/incidents/{incident_id}/acknowledge", headers=headers).status_code == 200
    assert c.post(f"/v1/incidents/{incident_id}/resolve", headers=headers).status_code == 200
    with factory() as db:
        actions = set(
            db.scalars(select(AuditEvent.action).where(AuditEvent.project_id == project_id))
        )
    assert {"alert_rule.created", "incident.acknowledged", "incident.resolved"} <= actions


def test_project_isolation_for_rules_and_incidents(client):
    c, _, project_a, factory = client
    project_b, _ = _project(factory, "other")
    with factory.begin() as db:
        rule = AlertRule(
            project_id=project_a,
            name="A",
            metric="error_rate",
            comparator="gt",
            threshold=Decimal(1),
        )
        db.add(rule)
        db.flush()
        rule_id = rule.id
    raw, _ = issue_key()
    with factory.begin() as db:
        db.add(ApiKey(project_id=project_b, key_digest=digest(raw), scopes=["traces:read"]))
    response = c.get(f"/v1/alerts/{rule_id}", headers={"Authorization": f"Bearer {raw}"})
    assert response.status_code == 404


def test_rule_crud_mute_and_evaluation_cursor(client):
    c, _, project_id, factory = client
    project_id, org_id = _project(factory, "crud")
    token, csrf = _owner_session(factory, org_id, project_id)
    c.cookies.set("tp_session", token)
    headers = {"X-TracePilot-Project": str(project_id), "X-CSRF-Token": csrf}
    created = c.post(
        "/v1/alerts",
        headers=headers,
        json={"name": "latency", "metric": "latency_p95", "comparator": "gt", "threshold": 20},
    )
    rule_id = created.json()["id"]
    assert (
        c.patch(f"/v1/alerts/{rule_id}", headers=headers, json={"enabled": False}).status_code
        == 200
    )
    assert (
        c.post(
            f"/v1/alerts/{rule_id}/mute",
            headers=headers,
            json={"until": (datetime.now(UTC) + timedelta(hours=1)).isoformat()},
        ).status_code
        == 200
    )
    assert c.post(f"/v1/alerts/{rule_id}/unmute", headers=headers).status_code == 200
    assert c.get(f"/v1/alerts/{rule_id}/evaluations", headers=headers).json()["items"] == []
    assert c.delete(f"/v1/alerts/{rule_id}", headers=headers).json() == {"ok": True}


def _webhook_fixture(factory, project_id):
    with factory.begin() as db:
        rule = AlertRule(
            project_id=project_id,
            name="safe-name",
            metric="error_rate",
            comparator="gt",
            threshold=Decimal("5"),
            notify_webhook=True,
        )
        db.add(rule)
        db.flush()
        incident = Incident(
            project_id=project_id,
            rule_id=rule.id,
            opened_at=NOW,
            status="open",
            last_value=Decimal("12"),
            peak_value=Decimal("12"),
        )
        db.add(incident)
        db.flush()
        note = Notification(
            project_id=project_id,
            incident_id=incident.id,
            kind="webhook",
            event="opened",
            created_at=NOW,
            delivery_state="pending",
            next_attempt_at=NOW,
        )
        db.add(note)
        db.flush()
        return note.id, incident.id


def test_webhook_delivers_locally_with_valid_hmac_and_sanitized_payload(client, caplog):
    _, _, project_id, factory = client
    notification_id, incident_id = _webhook_fixture(factory, project_id)
    seen = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = self.rfile.read(int(self.headers["Content-Length"]))
            seen.append((dict(self.headers), body))
            self.send_response(204)
            self.end_headers()

        def log_message(self, *_args):
            return

    server = HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        origin = f"http://127.0.0.1:{server.server_port}"
        settings = Settings(
            webhook_url=origin + "/notify",
            webhook_allowlist=origin,
            webhook_secret="fixture-secret",
        )
        with factory() as db:
            assert deliver_pending(db, settings, NOW) == 1
            db.commit()
            note = db.get(Notification, notification_id)
            assert note.delivery_state == "delivered" and note.attempts == 1
        headers, body = seen[0]
        normalized_headers = {key.lower(): value for key, value in headers.items()}
        stamp, _signature_value = normalized_headers["x-tracepilot-signature"].split(",v1=")
        assert (
            signature("fixture-secret", body, int(stamp[2:]))
            == normalized_headers["x-tracepilot-signature"]
        )
        assert normalized_headers["x-tracepilot-event"] == "opened"
        text = body.decode()
        assert str(incident_id) in text and "safe-name" in text
        assert (
            "trace contents" not in text
            and "fixture-secret" not in text
            and "authorization" not in text.lower()
        )
        assert "fixture-secret" not in caplog.text and "trace contents" not in caplog.text
    finally:
        server.shutdown()
        thread.join(5)
        server.server_close()


def test_webhook_retries_500_then_delivers(client):
    _, _, project_id, factory = client
    notification_id, _ = _webhook_fixture(factory, project_id)
    statuses = [500, 200]
    calls = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            status = statuses.pop(0)
            calls.append(status)
            self.send_response(status)
            self.end_headers()

        def log_message(self, *_args):
            return

    server = HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        origin = f"http://127.0.0.1:{server.server_port}"
        settings = Settings(
            webhook_url=origin + "/hook", webhook_allowlist=origin, webhook_secret="secret"
        )
        for attempt in range(2):
            with factory() as db:
                note = db.get(Notification, notification_id)
                note.next_attempt_at = NOW
                deliver_pending(db, settings, NOW + timedelta(seconds=attempt * 5))
                db.commit()
        with factory() as db:
            note = db.get(Notification, notification_id)
            assert calls == [500, 200] and note.attempts == 2 and note.delivery_state == "delivered"
    finally:
        server.shutdown()
        thread.join(5)
        server.server_close()


def test_webhook_gives_up_after_five_failures(client, monkeypatch):
    _, _, project_id, factory = client
    notification_id, _ = _webhook_fixture(factory, project_id)
    attempts = []

    class Response:
        status = 500

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

    def fail(_request, timeout):
        attempts.append(timeout)
        from urllib.error import HTTPError

        raise HTTPError("http://local", 500, "fixture", {}, None)

    class Opener:
        def open(self, request, timeout):
            return fail(request, timeout)

    monkeypatch.setattr("urllib.request.build_opener", lambda *_handlers: Opener())
    settings = Settings(
        webhook_url="http://127.0.0.1:9999/hook",
        webhook_allowlist="http://127.0.0.1:9999",
        webhook_secret="secret",
    )
    for tick in range(5):
        with factory() as db:
            note = db.get(Notification, notification_id)
            note.next_attempt_at = NOW
            deliver_pending(db, settings, NOW + timedelta(seconds=tick * 10))
            db.commit()
    with factory() as db:
        note = db.get(Notification, notification_id)
        assert attempts == [5] * 5
        assert (
            note.attempts == 5 and note.delivery_state == "failed" and note.next_attempt_at is None
        )


def test_runtime_non_allowlisted_webhook_is_never_called(client, monkeypatch):
    _, _, project_id, factory = client
    notification_id, _ = _webhook_fixture(factory, project_id)
    called = []
    monkeypatch.setattr(
        "urllib.request.build_opener",
        lambda *_handlers: called.append("opened") or object(),
    )
    settings = Settings.model_construct(
        webhook_url="http://127.0.0.1:9999/hook",
        webhook_allowlist="http://127.0.0.1:8888",
        webhook_secret="secret",
    )
    with factory() as db:
        deliver_pending(db, settings, NOW)
        db.commit()
        note = db.get(Notification, notification_id)
        assert called == [] and note.delivery_state == "failed"
