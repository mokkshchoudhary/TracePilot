import re

from fastapi.testclient import TestClient

from tracepilot_api.main import create_app

CATALOGUE = (
    "tracepilot_http_requests_total",
    "tracepilot_http_request_duration_seconds",
    "tracepilot_ingest_traces_total",
    "tracepilot_ingest_spans_total",
    "tracepilot_ingest_duration_seconds",
    "tracepilot_queue_depth",
    "tracepilot_jobs_total",
    "tracepilot_dropped_events_total",
    "tracepilot_worker_up",
    "tracepilot_scheduler_last_run_timestamp_seconds",
    "tracepilot_open_incidents",
)


def test_metrics_catalogue_and_safe_route_labels(client):
    c, key, _, _ = client
    response = c.get("/metrics")
    assert response.status_code == 200
    assert "text/plain" in response.headers["content-type"]
    for name in CATALOGUE:
        assert name in response.text
    trace_id = "1234567890abcdef1234567890abcdef"
    c.get(f"/v1/traces/{trace_id}", headers={"Authorization": f"Bearer {key}"})
    output = c.get("/metrics").text
    assert trace_id not in output
    assert key not in output
    assert re.search(
        r'tracepilot_http_requests_total\{[^}]*route="/v1/traces/\{trace_id\}"', output
    )


def test_metrics_labels_are_bounded_for_distinct_ids(client):
    c, key, _, _ = client
    headers = {"Authorization": f"Bearer {key}"}
    for i in range(25):
        c.get(f"/v1/traces/{i:032x}", headers=headers)
    output = c.get("/metrics").text
    series = [
        line for line in output.splitlines() if line.startswith("tracepilot_http_requests_total{")
    ]
    routes = {re.search(r'route="([^"]+)', line).group(1) for line in series}
    assert len(series) <= len(routes) * 4 * 8
    assert all("/v1/traces/" + f"{i:032x}" not in output for i in range(25))


def test_metrics_disabled_returns_404(client):
    from tracepilot_api.config import Settings

    app = create_app(Settings(metrics_enabled=False))
    assert TestClient(app).get("/metrics").status_code == 404


def test_ingest_metrics_result_labels_and_drop_counter(client, monkeypatch):
    c, key, _, _ = client
    headers = {"Authorization": f"Bearer {key}"}
    payload = {
        "trace_id": "abcdefabcdefabcdefabcdefabcdefab",
        "environment": "test",
        "spans": [
            {
                "span_id": "abcdefabcdefabcd",
                "name": "root",
                "kind": "internal",
                "started_at": "2026-01-01T00:00:00Z",
                "ended_at": "2026-01-01T00:00:01Z",
                "status": "ok",
            }
        ],
    }
    assert c.post("/v1/traces", json=payload, headers=headers).status_code == 201
    assert c.post("/v1/traces", json=payload, headers=headers).status_code == 200
    conflict = payload | {"spans": [payload["spans"][0] | {"name": "changed"}]}
    assert c.post("/v1/traces", json=conflict, headers=headers).status_code == 409
    c.post("/v1/traces/batch", json={"traces": [payload]}, headers=headers)
    output = c.get("/metrics").text
    assert 'endpoint="single",result="created"' in output
    assert 'endpoint="single",result="duplicate"' in output
    assert 'endpoint="single",result="conflict"' in output
    assert 'endpoint="batch",result="duplicate"' in output
    from tracepilot_api.metrics import DROPPED

    DROPPED.labels("body_too_large").inc()
    assert 'reason="body_too_large"' in c.get("/metrics").text


def test_queue_depth_scrape_survives_redis_down(client, monkeypatch):
    c, _, _, _ = client
    settings = c.app.state.settings
    monkeypatch.setattr(settings, "redis_url", "redis://127.0.0.1:1/14")
    assert c.get("/metrics").status_code == 200
