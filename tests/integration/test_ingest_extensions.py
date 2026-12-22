import copy
import gzip
import logging
from datetime import UTC, datetime, timedelta

from opentelemetry import trace
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceRequest
from opentelemetry.proto.common.v1.common_pb2 import KeyValue
from opentelemetry.sdk.trace import TracerProvider
from sqlalchemy import func, select

from tracepilot import TracePilot
from tracepilot.otel import configure_opentelemetry
from tracepilot_api.models import ApiKey, AuditEvent, OtlpStagedSpan, Project, Span, Trace
from tracepilot_api.routes.ingest_extensions import finalize_staged
from tracepilot_api.security import issue_key

BATCH_TRACE = {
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


def _trace(n: int):
    data = copy.deepcopy(BATCH_TRACE)
    data["trace_id"] = f"{n:032x}"
    return data


def _key(factory, project_id, scopes=("traces:write", "traces:read")):
    with factory.begin() as db:
        raw, hashed = issue_key()
        db.add(ApiKey(project_id=project_id, key_digest=hashed, scopes=list(scopes)))
    return raw


def test_batch_created_duplicate_conflict_invalid_in_order(client):
    c, key, _, factory = client
    first = _trace(101)
    conflict = copy.deepcopy(first)
    conflict["environment"] = "production"
    invalid = _trace(102)
    invalid["spans"][1]["parent_span_id"] = "e" * 16
    response = c.post(
        "/v1/traces/batch",
        json={"traces": [first, first, conflict, invalid]},
        headers={"Authorization": f"Bearer {key}"},
    )
    assert response.status_code == 200
    assert [r["status"] for r in response.json()["results"]] == [
        "created",
        "duplicate",
        "conflict",
        "invalid",
    ]
    assert response.json()["results"][3]["error_code"] == "invalid_trace"
    with factory() as db:
        assert db.scalar(select(func.count()).select_from(Trace)) == 1


def test_batch_envelope_and_limits(client):
    c, key, _, _ = client
    headers = {"Authorization": f"Bearer {key}"}
    assert (
        c.post(
            "/v1/traces/batch", json={"traces": [_trace(i) for i in range(51)]}, headers=headers
        ).status_code
        == 422
    )
    assert c.post("/v1/traces/batch", json=[_trace(1)], headers=headers).status_code == 422
    assert (
        c.post("/v1/traces/batch", content=b" " * (1024 * 1024 + 1), headers=headers).status_code
        == 413
    )


def test_batch_partial_failures_do_not_rollback_valid_items(client):
    c, key, _, factory = client
    invalid = _trace(205)
    invalid["spans"] = []
    response = c.post(
        "/v1/traces/batch",
        json={"traces": [_trace(201), invalid, _trace(202)]},
        headers={"Authorization": f"Bearer {key}"},
    )
    assert [row["status"] for row in response.json()["results"]] == [
        "created",
        "invalid",
        "created",
    ]
    with factory() as db:
        assert db.scalar(select(func.count()).select_from(Trace)) == 2


def test_batch_requires_write_scope(client):
    c, _, project_id, factory = client
    reader = _key(factory, project_id, ("traces:read",))
    result = c.post(
        "/v1/traces/batch",
        json={"traces": [_trace(301)]},
        headers={"Authorization": f"Bearer {reader}"},
    )
    assert result.status_code == 403


def test_real_sdk_batches_against_live_server(live_server):
    url, key, _ = live_server
    client = TracePilot(url, key, batch_max_delay=0.03, batch_max_traces=10)

    @client.trace("batch.test")
    def action(value):
        return value

    assert [action(i) for i in range(4)] == [0, 1, 2, 3]
    assert client.flush(3)
    client.shutdown(3)
    stats = client.stats()
    assert stats["batches_sent"] >= 1
    assert stats["dropped_export_error"] == 0
    assert stats["dropped_rejected"] == 0


def _kv(key, value):
    item = KeyValue(key=key)
    if isinstance(value, str):
        item.value.string_value = value
    elif isinstance(value, int):
        item.value.int_value = value
    return item


def _otlp_request(trace_id: bytes, spans: list[tuple[bytes, bytes, str, int, int, bool]]):
    req = ExportTraceServiceRequest()
    group = req.resource_spans.add()
    group.resource.attributes.extend(
        [_kv("service.name", "synthetic-service"), _kv("deployment.environment", "development")]
    )
    scope = group.scope_spans.add()
    for sid, parent, name, start, end, llm in spans:
        item = scope.spans.add(
            trace_id=trace_id,
            span_id=sid,
            parent_span_id=parent,
            name=name,
            start_time_unix_nano=start,
            end_time_unix_nano=end,
        )
        if llm:
            item.attributes.extend(
                [
                    _kv("gen_ai.response.model", "mock-gpt"),
                    _kv("gen_ai.provider.name", "mock"),
                    _kv("gen_ai.usage.input_tokens", 21),
                    _kv("gen_ai.usage.output_tokens", 8),
                    _kv("tracepilot.prompt_version", "v2"),
                    _kv("private.marker", "SECRET-OTLP-MARKER"),
                ]
            )
        return item
    return req


def test_real_otlp_producer_is_allowlisted_and_sanitised(live_server, caplog):
    url, key, factory = live_server
    caplog.set_level(logging.DEBUG)
    provider = TracerProvider()
    configure_opentelemetry(provider, api_url=url, api_key=key)
    tracer = provider.get_tracer("integration")
    with tracer.start_as_current_span("support.request") as root:
        with tracer.start_as_current_span("reply.generate") as llm:
            llm.set_attribute("gen_ai.response.model", "mock-gpt")
            llm.set_attribute("gen_ai.usage.input_tokens", 21)
            llm.set_attribute("gen_ai.usage.output_tokens", 8)
            llm.set_attribute("private.marker", "SECRET-OTLP-MARKER")
            llm.add_event("exception", {"exception.message": "SECRET-OTLP-MARKER"})
            llm.set_status(trace.Status(trace.StatusCode.ERROR))
        root.set_attribute("tracepilot.kind", "internal")
    provider.force_flush()
    provider.shutdown()
    with factory() as db:
        assert finalize_staged(db, datetime.now(UTC) + timedelta(seconds=60)) >= 1
        saved = db.scalar(select(Trace))
        spans = list(db.scalars(select(Span)))
        assert saved and saved.span_count == 2
        generated = next(item for item in spans if item.model == "mock-gpt")
        assert generated.kind == "llm" and generated.status == "error"
        assert generated.input_tokens == 21 and generated.output_tokens == 8
        staged = list(db.scalars(select(OtlpStagedSpan)))
        audit = list(db.scalars(select(AuditEvent)))
        assert "SECRET-OTLP-MARKER" not in repr(spans + [saved] + staged + audit)
        assert "SECRET-OTLP-MARKER" not in caplog.text


def test_otlp_out_of_order_and_duplicate_delivery_finalises_one_trace(client):
    c, key, _, factory = client
    tid = bytes.fromhex("71" * 16)
    base = 1_800_000_000_000_000_000
    parts = [
        [(bytes.fromhex("03" * 8), bytes.fromhex("02" * 8), "leaf", base + 2, base + 3, False)],
        [(bytes.fromhex("01" * 8), b"", "root", base, base + 10, False)],
        [(bytes.fromhex("02" * 8), bytes.fromhex("01" * 8), "middle", base + 1, base + 5, False)],
    ]
    for batch in [parts[0], parts[1], parts[2], parts[2]]:
        # Encode one protobuf ExportTraceServiceRequest per HTTP request.
        request = ExportTraceServiceRequest()
        group = request.resource_spans.add()
        scope = group.scope_spans.add()
        for sid, parent, name, start, end, _ in batch:
            scope.spans.add(
                trace_id=tid,
                span_id=sid,
                parent_span_id=parent,
                name=name,
                start_time_unix_nano=start,
                end_time_unix_nano=end,
            )
        response = c.post(
            "/v1/otlp/v1/traces",
            content=request.SerializeToString(),
            headers={"Authorization": f"Bearer {key}", "Content-Type": "application/x-protobuf"},
        )
        assert response.status_code == 200
    with factory() as db:
        assert finalize_staged(db, datetime.now(UTC) + timedelta(seconds=60)) == 1
        assert db.scalar(select(func.count()).select_from(Trace)) == 1
        assert db.scalar(select(func.count()).select_from(Span)) == 3


def test_otlp_missing_parent_finalises_incomplete_and_detail_exposes_reason(client):
    c, key, _, factory = client
    request = ExportTraceServiceRequest()
    span = (
        request.resource_spans.add()
        .scope_spans.add()
        .spans.add(
            trace_id=bytes.fromhex("72" * 16),
            span_id=bytes.fromhex("12" * 8),
            parent_span_id=bytes.fromhex("13" * 8),
            name="orphan",
            start_time_unix_nano=1800000000000000000,
            end_time_unix_nano=1800000001000000000,
        )
    )
    response = c.post(
        "/v1/otlp/v1/traces",
        content=request.SerializeToString(),
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/x-protobuf"},
    )
    assert response.status_code == 200
    with factory() as db:
        finalize_staged(db, datetime.now(UTC) + timedelta(seconds=600))
        trace_row = db.get(Trace, (db.scalar(select(Trace.project_id)), span.trace_id.hex()))
        assert trace_row.incomplete and trace_row.incomplete_reason == "missing_parent"
    detail = c.get(
        f"/v1/traces/{span.trace_id.hex()}", headers={"Authorization": f"Bearer {key}"}
    ).json()
    assert detail["incomplete"] is True and detail["incomplete_reason"] == "missing_parent"
    assert c.get("/v1/traces?incomplete=true", headers={"Authorization": f"Bearer {key}"}).json()[
        "items"
    ][0]["incomplete"]
    assert (
        c.get("/v1/traces?incomplete=false", headers={"Authorization": f"Bearer {key}"}).json()[
            "items"
        ]
        == []
    )


def test_otlp_span_limit_flags_trace_and_keeps_bounded_tree(client):
    c, key, _, factory = client
    req = ExportTraceServiceRequest()
    scope = req.resource_spans.add().scope_spans.add()
    root_id = bytes.fromhex("16" * 8)
    for number in range(101):
        if number == 0:
            scope.spans.add(
                trace_id=bytes.fromhex("76" * 16),
                span_id=root_id,
                name="root",
                start_time_unix_nano=1800000000000000000,
                end_time_unix_nano=1800000001000000000,
            )
        else:
            scope.spans.add(
                trace_id=bytes.fromhex("76" * 16),
                span_id=number.to_bytes(8, "big"),
                parent_span_id=root_id,
                name="child",
                start_time_unix_nano=1800000000000000000,
                end_time_unix_nano=1800000001000000000,
            )
    response = c.post(
        "/v1/otlp/v1/traces",
        content=req.SerializeToString(),
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/x-protobuf"},
    )
    assert response.status_code == 200
    with factory() as db:
        assert finalize_staged(db, datetime.now(UTC) + timedelta(seconds=600)) == 1
        saved = db.get(Trace, (db.scalar(select(Trace.project_id)), "76" * 16))
        assert saved.incomplete and saved.incomplete_reason == "span_limit"
        assert saved.span_count <= 100


def test_otlp_span_cap_and_project_staging_bound(client, monkeypatch):
    c, key, project_id, factory = client
    from tracepilot_api.config import get_settings

    settings = get_settings()
    monkeypatch.setattr(settings, "otlp_max_staged_spans_per_project", 1)
    req = ExportTraceServiceRequest()
    group = req.resource_spans.add()
    scope = group.scope_spans.add()
    for number in (1, 2):
        scope.spans.add(
            trace_id=bytes.fromhex("73" * 16),
            span_id=number.to_bytes(8, "big"),
            name="span",
            start_time_unix_nano=1800000000000000000,
            end_time_unix_nano=1800000001000000000,
        )
    response = c.post(
        "/v1/otlp/v1/traces",
        content=req.SerializeToString(),
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/x-protobuf"},
    )
    assert response.status_code == 429 and response.json()["error"]["code"] == "staging_full"
    with factory() as db:
        assert (
            db.scalar(
                select(func.count())
                .select_from(OtlpStagedSpan)
                .where(OtlpStagedSpan.project_id == project_id)
            )
            == 1
        )


def test_otlp_gzip_and_rejects_invalid_protobuf_without_echo(client):
    c, key, _, _ = client
    req = ExportTraceServiceRequest()
    group = req.resource_spans.add()
    group.scope_spans.add().spans.add(
        trace_id=bytes.fromhex("74" * 16),
        span_id=bytes.fromhex("14" * 8),
        name="gzip",
        start_time_unix_nano=1800000000000000000,
        end_time_unix_nano=1800000001000000000,
    )
    headers = {
        "Authorization": f"Bearer {key}",
        "Content-Type": "application/x-protobuf",
        "Content-Encoding": "gzip",
    }
    gzip_response = c.post(
        "/v1/otlp/v1/traces", content=gzip.compress(req.SerializeToString()), headers=headers
    )
    assert gzip_response.status_code == 200, gzip_response.text
    invalid = c.post(
        "/v1/otlp/v1/traces",
        content=b"SECRET-OTLP-MARKER",
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/x-protobuf"},
    )
    assert invalid.status_code == 400 and "SECRET-OTLP-MARKER" not in invalid.text
    bomb = c.post(
        "/v1/otlp/v1/traces", content=gzip.compress(b"x" * (4 * 1024 * 1024 + 1)), headers=headers
    )
    assert bomb.status_code == 413


def test_otlp_json_is_415_and_project_staging_isolated(client):
    c, key_a, project_a, factory = client
    key_b = _key(factory, project_a)
    assert (
        c.post(
            "/v1/otlp/v1/traces", json={}, headers={"Authorization": f"Bearer {key_a}"}
        ).status_code
        == 415
    )
    with factory.begin() as db:
        project_b = Project(
            name="otlp-project-b",
            organization_id=db.scalar(select(Project.organization_id).limit(1)),
        )
        db.add(project_b)
        db.flush()
        project_b_id = project_b.id
    key_b = _key(factory, project_b_id)
    for key in (key_a, key_b):
        req = ExportTraceServiceRequest()
        req.resource_spans.add().scope_spans.add().spans.add(
            trace_id=bytes.fromhex("75" * 16),
            span_id=bytes.fromhex("15" * 8),
            name="stage",
            start_time_unix_nano=1800000000000000000,
            end_time_unix_nano=1800000001000000000,
        )
        assert (
            c.post(
                "/v1/otlp/v1/traces",
                content=req.SerializeToString(),
                headers={
                    "Authorization": f"Bearer {key}",
                    "Content-Type": "application/x-protobuf",
                },
            ).status_code
            == 200
        )
    with factory() as db:
        assert (
            db.scalar(
                select(func.count())
                .select_from(OtlpStagedSpan)
                .where(OtlpStagedSpan.trace_id == "75" * 16)
            )
            == 2
        )
