import secrets
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import select
from sqlalchemy.exc import DBAPIError

from tracepilot_api.models import (
    ApiKey,
    AuditEvent,
    AuthSession,
    Membership,
    ModelPrice,
    Organization,
    Project,
    User,
)
from tracepilot_api.schemas import TraceIn
from tracepilot_api.security import digest, issue_key
from tracepilot_api.services.ingest import ingest


def _body(trace_id, *, start, input_tokens=100, cached=40, output_tokens=10, service="support-api"):
    root_start = start
    return {
        "trace_id": trace_id,
        "service": service,
        "environment": "test",
        "spans": [
            {
                "span_id": "a" * 16,
                "parent_span_id": None,
                "name": "request",
                "kind": "internal",
                "started_at": root_start.isoformat(),
                "ended_at": (root_start + timedelta(milliseconds=100)).isoformat(),
                "status": "ok",
            },
            {
                "span_id": "b" * 16,
                "parent_span_id": "a" * 16,
                "name": "reply.generate",
                "kind": "llm",
                "started_at": (root_start + timedelta(milliseconds=10)).isoformat(),
                "ended_at": (root_start + timedelta(milliseconds=40)).isoformat(),
                "status": "ok",
                "model": "fixture-model",
                "provider": "fixture",
                "prompt_version": "fixture-v1",
                "input_tokens": input_tokens,
                "cached_input_tokens": cached,
                "output_tokens": output_tokens,
            },
            {
                "span_id": "c" * 16,
                "parent_span_id": "a" * 16,
                "name": "local.generate",
                "kind": "llm",
                "started_at": (root_start + timedelta(milliseconds=15)).isoformat(),
                "ended_at": (root_start + timedelta(milliseconds=95)).isoformat(),
                "status": "ok",
                "model": "unpriced-local-model",
                "provider": "local",
            },
        ],
    }


def _price(
    factory, organization_id, *, starts, ends=None, input_rate="2", cached_rate="1", output_rate="3"
):
    with factory.begin() as db:
        db.add(
            ModelPrice(
                organization_id=organization_id,
                provider="fixture",
                model="fixture-model",
                currency="USD",
                input_per_million=Decimal(input_rate),
                cached_input_per_million=Decimal(cached_rate),
                output_per_million=Decimal(output_rate),
                effective_from=starts,
                effective_to=ends,
            )
        )


def test_analytics_costs_use_cached_rates_and_root_latency(client):
    c, key, project_id, factory = client
    with factory() as db:
        project = db.get(Project, project_id)
        org_id = project.organization_id
    start = datetime(2026, 4, 1, 12, tzinfo=UTC)
    _price(factory, org_id, starts=datetime(2020, 1, 1, tzinfo=UTC))
    response = c.post(
        "/v1/traces",
        json=_body("1" * 32, start=start),
        headers={"Authorization": f"Bearer {key}"},
    )
    assert response.status_code == 201
    invalid = _body("6" * 32, start=start)
    invalid["spans"][1]["cached_input_tokens"] = 101
    rejected = c.post("/v1/traces", json=invalid, headers={"Authorization": f"Bearer {key}"})
    assert rejected.status_code == 422
    assert rejected.json()["error"]["code"] == "invalid_trace"
    missing_counts = _body("5" * 32, start=start + timedelta(hours=1))
    llm_with_unknown_usage = missing_counts["spans"][1]
    for field in ("input_tokens", "cached_input_tokens", "output_tokens"):
        llm_with_unknown_usage.pop(field)
    assert (
        c.post(
            "/v1/traces", json=missing_counts, headers={"Authorization": f"Bearer {key}"}
        ).status_code
        == 201
    )
    h = {"Authorization": f"Bearer {key}"}
    overview = c.get("/v1/analytics/overview?environment=test&service=support-api", headers=h)
    assert overview.status_code == 200, overview.text
    data = overview.json()
    assert data["request_count"] == 2
    assert data["latency_ms"]["p95"] == 100
    assert data["tokens"] == {"input": 100, "cached_input": 40, "output": 10, "total": 110}
    assert data["cost"]["by_currency"] == [{"currency": "USD", "amount": "0.00019000000000000000"}]
    assert data["cost"]["priced_span_count"] == 1
    assert data["cost"]["unpriced_span_count"] == 3
    assert data["cost"]["partial"] is True
    # An unpriced span makes a bucket partial; it must not blank the priced part of the chart.
    series = c.get(
        "/v1/analytics/timeseries?metric=cost&bucket=hour"
        "&start_from=2026-04-01T12:00:00Z&start_to=2026-04-01T14:00:00Z",
        headers=h,
    ).json()["items"]
    assert [(item["value"], item["partial"]) for item in series] == [
        ("0.00019000000000000000", True),
        (None, True),
    ]
    models = c.get("/v1/analytics/models", headers=h).json()
    fixture_model = next(row for row in models if row["model"] == "fixture-model")
    assert fixture_model["cost"]["by_currency"][0]["amount"] == "0.00019000000000000000"
    groups = c.get("/v1/analytics/costs?group_by=prompt_version", headers=h).json()
    assert groups[0]["key"] == "fixture-v1"
    assert groups[0]["trace_filter"] == {"prompt_version": "fixture-v1"}
    filtered = c.get(
        "/v1/traces?provider=fixture&prompt_version=fixture-v1&service=support-api", headers=h
    ).json()["items"]
    assert {row["trace_id"] for row in filtered} == {"1" * 32, "5" * 32}


def test_zero_traffic_timeseries_zero_fill_and_cap(client):
    c, key, _, _ = client
    h = {"Authorization": f"Bearer {key}"}
    result = c.get("/v1/analytics/overview?environment=missing", headers=h).json()
    assert result["request_count"] == result["error_count"] == 0
    assert result["error_rate"] is None
    assert result["latency_ms"] == {"p50": None, "p95": None, "p99": None}
    series = c.get(
        "/v1/analytics/timeseries?metric=requests&bucket=day&start_from=2026-01-01T00:00:00Z&start_to=2026-01-04T00:00:00Z",
        headers=h,
    )
    assert [item["value"] for item in series.json()["items"]] == [0, 0, 0]
    too_many = c.get(
        "/v1/analytics/timeseries?metric=errors&bucket=hour&start_from=2026-01-01T00:00:00Z&start_to=2026-02-01T00:00:00Z",
        headers=h,
    )
    assert too_many.status_code == 422
    assert too_many.json()["error"]["code"] == "bucket_limit"


def _owner_session(factory, organization_id, project_id, role="owner"):
    token, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    with factory.begin() as db:
        user = User(
            email=f"{uuid.uuid4().hex}@example.test",
            display_name="Owner",
            password_hash="unused",
        )
        db.add(user)
        db.flush()
        db.add(Membership(organization_id=organization_id, user_id=user.id, role=role))
        db.add(
            AuthSession(
                user_id=user.id,
                token_digest=digest(token),
                csrf_digest=digest(csrf),
                expires_at=datetime.now(UTC) + timedelta(hours=1),
                absolute_expires_at=datetime.now(UTC) + timedelta(days=1),
            )
        )
    return token, csrf


def test_price_interval_conflicts_are_409_and_builtin_is_read_only(client):
    c, _, project_id, factory = client
    with factory() as db:
        organization_id = db.get(Project, project_id).organization_id
    _price(
        factory,
        None,
        starts=datetime(2020, 1, 1, tzinfo=UTC),
    )
    with factory() as db:
        builtin = db.scalar(
            select(ModelPrice).where(
                ModelPrice.organization_id.is_(None), ModelPrice.provider == "fixture"
            )
        )
        builtin_id = builtin.id
        # The database rejects edits to price rows (only closing an interval is allowed).
        builtin.model = "edited-model"
        with pytest.raises(DBAPIError):
            db.commit()
        db.rollback()
    token, csrf = _owner_session(factory, organization_id, project_id)
    h = {
        "Cookie": f"tp_session={token}",
        "X-CSRF-Token": csrf,
        "X-TracePilot-Project": str(project_id),
    }
    body = {
        "provider": "fixture",
        "model": "new-model",
        "currency": "USD",
        "input_per_million": "1.250000",
        "cached_input_per_million": "0.500000",
        "output_per_million": "2.000000",
        "effective_from": "2026-01-01T00:00:00Z",
    }
    builtin_close = c.post(
        f"/v1/pricing/{builtin_id}/close",
        json={"effective_to": "2026-06-01T00:00:00Z"},
        headers=h,
    )
    assert builtin_close.status_code in {403, 404}
    first = c.post("/v1/pricing", json=body, headers=h)
    assert first.status_code == 201, first.text
    second = c.post("/v1/pricing", json=body, headers=h)
    assert second.status_code == 409
    assert second.json()["error"]["code"] == "price_overlap"
    closed = c.post(
        f"/v1/pricing/{first.json()['id']}/close",
        json={"effective_to": "2026-06-01T00:00:00Z"},
        headers=h,
    )
    assert closed.status_code == 200, closed.text
    with factory() as db:
        actions = set(
            db.scalars(
                select(AuditEvent.action).where(
                    AuditEvent.organization_id == organization_id,
                    AuditEvent.action.in_(["pricing.created", "pricing.closed"]),
                )
            )
        )
    assert actions == {"pricing.created", "pricing.closed"}
    assert any(row["id"] == str(builtin_id) for row in c.get("/v1/pricing", headers=h).json())
    mock_id = str(builtin_id)
    assert (
        c.post(
            f"/v1/pricing/{mock_id}/close", json={"effective_to": "2026-01-01T00:00:00Z"}, headers=h
        ).status_code
        == 404
    )


def test_concurrent_overlapping_price_inserts_are_serialized_by_postgres(client):
    c, _, project_id, factory = client
    with factory() as db:
        organization_id = db.get(Project, project_id).organization_id
    token, csrf = _owner_session(factory, organization_id, project_id)
    h = {
        "Cookie": f"tp_session={token}",
        "X-CSRF-Token": csrf,
        "X-TracePilot-Project": str(project_id),
    }
    body = {
        "provider": "parallel",
        "model": "same-model",
        "currency": "USD",
        "input_per_million": "1",
        "cached_input_per_million": "1",
        "output_per_million": "1",
        "effective_from": "2026-01-01T00:00:00Z",
    }
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: c.post("/v1/pricing", json=body, headers=h), range(2)))
    assert sorted(response.status_code for response in results) == [201, 409]


def test_price_change_mid_period_is_selected_by_span_start(client):
    c, key, project_id, factory = client
    with factory() as db:
        organization_id = db.get(Project, project_id).organization_id
    old_start = datetime(2020, 1, 1, tzinfo=UTC)
    cutover = datetime(2026, 4, 1, 12, tzinfo=UTC)
    _price(factory, organization_id, starts=old_start, ends=cutover)
    _price(
        factory, organization_id, starts=cutover, input_rate="4", cached_rate="2", output_rate="6"
    )
    h = {"Authorization": f"Bearer {key}"}
    for digit, start in (("3", cutover - timedelta(days=1)), ("4", cutover)):
        result = c.post(
            "/v1/traces",
            json=_body(digit * 32, start=start),
            headers=h,
        )
        assert result.status_code == 201
    costs = c.get("/v1/analytics/overview", headers=h).json()["cost"]
    # (60*2 + 40*1 + 10*3 + 60*4 + 40*2 + 10*6) / 1,000,000
    assert costs["by_currency"][0]["amount"] == "0.00057000000000000000"
    assert costs["priced_span_count"] == 2
    assert costs["partial"] is True


def test_analytics_are_project_and_organization_scoped(client):
    c, key_a, project_a, factory = client
    with factory.begin() as db:
        org_a = db.get(Project, project_a).organization_id
        org_b = Organization(name="other-org")
        db.add(org_b)
        db.flush()
        project_b = Project(name="other-project", organization_id=org_b.id)
        db.add(project_b)
        db.flush()
        key_b, key_digest = issue_key()
        db.add(ApiKey(project_id=project_b.id, key_digest=key_digest))
        db.add(
            ModelPrice(
                organization_id=org_a,
                provider="private-a",
                model="private-model",
                currency="USD",
                input_per_million=Decimal("1"),
                cached_input_per_million=Decimal("1"),
                output_per_million=Decimal("1"),
                effective_from=datetime(2020, 1, 1, tzinfo=UTC),
            )
        )
        ingest(
            db,
            project_b.id,
            TraceIn.model_validate(_body("2" * 32, start=datetime(2026, 4, 1, tzinfo=UTC))),
        )
    h_a = {"Authorization": f"Bearer {key_a}"}
    h_b = {"Authorization": f"Bearer {key_b}"}
    assert c.get("/v1/analytics/overview", headers=h_a).json()["request_count"] == 0
    assert c.get("/v1/analytics/overview", headers=h_b).json()["request_count"] == 1
    assert c.get("/v1/pricing", headers=h_b).status_code == 200
    rows_b = c.get("/v1/pricing", headers=h_b).json()
    assert all(row["organization_id"] is None for row in rows_b)
    assert not any(row["provider"] == "private-a" for row in rows_b)
    assert c.get("/v1/analytics/models", headers=h_a).json() == []
    assert c.get("/v1/analytics/costs?group_by=model", headers=h_a).json() == []
    assert (
        c.get("/v1/analytics/timeseries?metric=requests&bucket=day", headers=h_a).json()["items"][
            -1
        ]["value"]
        == 0
    )
    user_b = User(
        email=f"{uuid.uuid4().hex}@example.test",
        display_name="Member B",
        password_hash="unused",
    )
    with factory.begin() as db:
        db.add(user_b)
        db.flush()
        db.add(Membership(organization_id=org_b.id, user_id=user_b.id, role="viewer"))
        token, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        db.add(
            AuthSession(
                user_id=user_b.id,
                token_digest=digest(token),
                csrf_digest=digest(csrf),
                expires_at=datetime.now(UTC) + timedelta(hours=1),
                absolute_expires_at=datetime.now(UTC) + timedelta(days=1),
            )
        )
    cross_org = c.get(
        "/v1/analytics/overview",
        headers={"Cookie": f"tp_session={token}", "X-TracePilot-Project": str(project_a)},
    )
    assert cross_org.status_code == 404


def test_viewer_can_read_analytics_but_cannot_create_prices(client):
    c, _, project_id, factory = client
    with factory() as db:
        organization_id = db.get(Project, project_id).organization_id
    token, csrf = _owner_session(factory, organization_id, project_id, role="viewer")
    headers = {
        "Cookie": f"tp_session={token}",
        "X-CSRF-Token": csrf,
        "X-TracePilot-Project": str(project_id),
    }
    assert c.get("/v1/analytics/overview", headers=headers).status_code == 200
    response = c.post(
        "/v1/pricing",
        json={
            "provider": "fixture",
            "model": "viewer-model",
            "currency": "USD",
            "input_per_million": "0",
            "cached_input_per_million": "0",
            "output_per_million": "0",
            "effective_from": "2026-01-01T00:00:00Z",
        },
        headers=headers,
    )
    assert response.status_code == 403
