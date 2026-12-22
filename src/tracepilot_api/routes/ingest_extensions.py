"""Batch and allowlisted OTLP ingestion endpoints."""

import json
import re
import time
import uuid
import zlib
from datetime import UTC, datetime, timedelta
from typing import cast

from fastapi import APIRouter, Depends, Request
from google.protobuf.message import DecodeError
from pydantic import ValidationError
from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from tracepilot_api.db import get_db
from tracepilot_api.errors import ApiError
from tracepilot_api.metrics import DROPPED, INGEST_DURATION, INGEST_SPANS, INGEST_TRACES
from tracepilot_api.models import OtlpStagedSpan, Trace
from tracepilot_api.schemas import SpanIn, TraceIn
from tracepilot_api.security import require_project_write
from tracepilot_api.services.ingest import ingest

router = APIRouter(prefix="/v1", tags=["traces"])
_LABEL = re.compile(r"[^A-Za-z0-9_.:/-]")
_IDENT = re.compile(r"[^A-Za-z0-9_.:@/-]")


def _safe_name(value: str) -> str:
    return _LABEL.sub("_", value)[:128] or "span"


def _safe_identifier(value: str, max_length: int = 64) -> str | None:
    result = _IDENT.sub("_", value)[:max_length]
    return result or None


def _environment(value: str) -> str:
    result = re.sub(r"[^a-z0-9_-]", "_", value.lower())[:32]
    return result if result and result[0].isalnum() else "development"


def _provider(value: str) -> str | None:
    result = re.sub(r"[^a-z0-9_.-]", "_", value.lower())[:64]
    return result if result and result[0].isalnum() else None


@router.post("/traces/batch", operation_id="ingest_trace_batch")
async def create_trace_batch(
    request: Request,
    db: Session = Depends(get_db),  # noqa: B008
    project_id: uuid.UUID = Depends(require_project_write),  # noqa: B008
):
    started = time.perf_counter()
    try:
        envelope = json.loads(await request.body())
    except (ValueError, UnicodeDecodeError):
        raise ApiError(422, "invalid_request", "Batch envelope must be a JSON object.") from None
    if (
        not isinstance(envelope, dict)
        or set(envelope) != {"traces"}
        or not isinstance(envelope["traces"], list)
    ):
        raise ApiError(422, "invalid_request", "Batch envelope must contain a traces array.")
    traces = envelope["traces"]
    if not 1 <= len(traces) <= 50:
        raise ApiError(422, "invalid_request", "Batch must contain between 1 and 50 traces.")
    results = []
    for raw in traces:
        try:
            payload = TraceIn.model_validate(raw)
            created = ingest(db, project_id, payload)
            results.append(
                {
                    "trace_id": payload.trace_id,
                    "status": "created" if created else "duplicate",
                    "error_code": None,
                }
            )
            INGEST_TRACES.labels("batch", "created" if created else "duplicate").inc()
            INGEST_SPANS.labels("batch").inc(len(payload.spans))
        except ApiError as exc:
            trace_id = (
                raw.get("trace_id")
                if isinstance(raw, dict)
                and isinstance(raw.get("trace_id"), str)
                and re.fullmatch(r"[0-9a-f]{32}", raw["trace_id"])
                else None
            )
            if exc.status == 409:
                INGEST_TRACES.labels("batch", "conflict").inc()
                results.append({"trace_id": trace_id, "status": "conflict", "error_code": exc.code})
            else:
                INGEST_TRACES.labels("batch", "invalid").inc()
                results.append({"trace_id": trace_id, "status": "invalid", "error_code": exc.code})
        except ValidationError:
            INGEST_TRACES.labels("batch", "invalid").inc()
            trace_id = (
                raw.get("trace_id")
                if isinstance(raw, dict)
                and isinstance(raw.get("trace_id"), str)
                and re.fullmatch(r"[0-9a-f]{32}", raw["trace_id"])
                else None
            )
            results.append(
                {"trace_id": trace_id, "status": "invalid", "error_code": "invalid_trace"}
            )
    INGEST_DURATION.labels("batch").observe(time.perf_counter() - started)
    return {"results": results}


def _attrs(items) -> dict:
    result = {}
    for item in items:
        value = item.value
        kind = value.WhichOneof("value")
        if kind == "string_value":
            result[item.key] = value.string_value
        elif kind == "int_value":
            result[item.key] = value.int_value
        elif kind == "bool_value":
            result[item.key] = value.bool_value
    return result


def _mapped_span(span, resource: dict, default_environment: str) -> dict | None:
    trace_id, span_id = span.trace_id.hex(), span.span_id.hex()
    if (
        not trace_id
        or len(trace_id) != 32
        or set(trace_id) == {"0"}
        or len(span_id) != 16
        or set(span_id) == {"0"}
    ):
        return None
    attrs = _attrs(span.attributes)
    gen_ai = any(key.startswith("gen_ai.") for key in attrs)
    kind = attrs.get("tracepilot.kind")
    if kind not in {"internal", "tool", "retrieval", "llm"}:
        kind = "llm" if gen_ai else "internal"
    status = "error" if span.status.code == 2 else "ok"
    parent = (
        span.parent_span_id.hex()
        if span.parent_span_id and set(span.parent_span_id) != {0}
        else None
    )
    model = attrs.get("gen_ai.response.model") or attrs.get("gen_ai.request.model")
    model = _safe_identifier(str(model), 128) if model is not None else None
    provider = attrs.get("gen_ai.provider.name") or attrs.get("gen_ai.system")
    provider = _provider(str(provider)) if provider is not None else None
    error_type = (
        re.sub(r"[^A-Za-z0-9_.]", "_", str(attrs["tracepilot.error_type"]))[:64]
        if attrs.get("tracepilot.error_type")
        else None
    )
    if error_type and not (error_type[0].isalpha() or error_type[0] == "_"):
        error_type = "_" + error_type

    def count(key):
        val = attrs.get(key)
        return (
            val
            if isinstance(val, int) and not isinstance(val, bool) and 0 <= val <= 10_000_000
            else None
        )

    start = datetime.fromtimestamp(span.start_time_unix_nano / 1e9, UTC)
    end = datetime.fromtimestamp(span.end_time_unix_nano / 1e9, UTC)
    if end < start:
        return None
    return {
        "span_id": span_id,
        "parent_span_id": parent,
        "name": _safe_name(span.name or "span"),
        "kind": kind,
        "started_at": start.isoformat(),
        "ended_at": end.isoformat(),
        "status": status,
        "model": model,
        "provider": provider,
        "input_tokens": count("gen_ai.usage.input_tokens"),
        "output_tokens": count("gen_ai.usage.output_tokens"),
        "error_type": error_type,
        "session_id": _safe_identifier(str(attrs["tracepilot.session_id"]), 128)
        if attrs.get("tracepilot.session_id")
        else None,
        "prompt_version": _safe_identifier(str(attrs["tracepilot.prompt_version"]), 128)
        if attrs.get("tracepilot.prompt_version")
        else None,
        "environment": _environment(
            str(
                attrs.get(
                    "deployment.environment",
                    resource.get("deployment.environment", default_environment),
                )
            )
        ),
        "service": _safe_identifier(str(resource["service.name"]), 64)
        if resource.get("service.name")
        else None,
    }


def _complete(items: list[dict]) -> bool:
    ids = {item["span_id"] for item in items}
    roots = [item for item in items if item["parent_span_id"] is None]
    return len(roots) == 1 and all(
        item["parent_span_id"] is None or item["parent_span_id"] in ids for item in items
    )


def _store_incomplete(
    db: Session, project_id: uuid.UUID, trace_id: str, items: list[dict], reason: str
) -> None:
    """Store a bounded incomplete trace under a synthetic ``otlp.incomplete`` root.

    Spans whose parents never arrived, and additional roots, are attached to this
    internal error root so the persisted tree remains connected and inspectable.
    """
    if reason == "span_limit" and len(items) > 99:
        items = items[:99]
    roots = [item for item in items if item["parent_span_id"] is None]
    missing = [
        item
        for item in items
        if item["parent_span_id"] is not None
        and item["parent_span_id"] not in {s["span_id"] for s in items}
    ]
    if reason == "multiple_roots":
        attach = roots[1:] + missing
    elif reason == "missing_parent":
        attach = missing
    else:
        attach = roots + missing
    occupied = {item["span_id"] for item in items}
    synthetic = "f" * 16
    while synthetic in occupied:
        synthetic = uuid.uuid4().hex[:16]
    starts = [datetime.fromisoformat(item["started_at"]) for item in items]
    ends = [datetime.fromisoformat(item["ended_at"]) for item in items]
    root = {
        "span_id": synthetic,
        "parent_span_id": None,
        "name": "otlp.incomplete",
        "kind": "internal",
        "started_at": min(starts).isoformat(),
        "ended_at": max(ends).isoformat(),
        "status": "error",
    }
    for item in attach:
        item["parent_span_id"] = synthetic
    # Keep the real root below the synthetic root when there is no missing parent.
    if reason in {"multiple_roots", "span_limit"} and roots:
        roots[0]["parent_span_id"] = synthetic
    items.append(root)
    env = next(
        (item.get("environment") for item in items if item.get("environment")), "development"
    )
    service = next((item.get("service") for item in items if item.get("service")), None)
    session_id = next((item.get("session_id") for item in items if item.get("session_id")), None)
    trace_payload = TraceIn(
        trace_id=trace_id,
        environment=cast(str, env),
        service=service,
        session_id=session_id,
        spans=[
            SpanIn(**{k: v for k, v in item.items() if k in SpanIn.model_fields}) for item in items
        ],
    )
    try:
        created = ingest(db, project_id, trace_payload)
        if created:
            db.execute(
                update(Trace)
                .where(Trace.project_id == project_id, Trace.trace_id == trace_id)
                .values(incomplete=True, incomplete_reason=reason)
            )
            db.commit()
    except Exception:
        db.rollback()


def finalize_staged(
    db: Session,
    now: datetime | None = None,
    *,
    project_id: uuid.UUID | None = None,
    max_traces: int = 100,
) -> int:
    now = now or datetime.now(UTC)
    from tracepilot_api.config import get_settings

    grace = max(1, get_settings().otlp_grace_seconds)
    query = (
        select(OtlpStagedSpan.project_id, OtlpStagedSpan.trace_id)
        .group_by(OtlpStagedSpan.project_id, OtlpStagedSpan.trace_id)
        .order_by(func.min(OtlpStagedSpan.received_at))
        .limit(max_traces)
    )
    if project_id:
        query = query.where(OtlpStagedSpan.project_id == project_id)
    keys = list(db.execute(query))
    count = 0
    for pid, tid in keys:
        rows = list(
            db.scalars(
                select(OtlpStagedSpan)
                .where(OtlpStagedSpan.project_id == pid, OtlpStagedSpan.trace_id == tid)
                .order_by(OtlpStagedSpan.received_at)
            )
        )
        if not rows:
            continue
        items = [row.payload for row in rows]
        last, first = max(row.received_at for row in rows), min(row.received_at for row in rows)
        complete = _complete(items)
        hit_limit = any(row.span_limit_hit for row in rows)
        ready = now - last >= timedelta(seconds=grace)
        timed_out = now - first >= timedelta(seconds=grace * 10)
        if not ((complete and ready) or timed_out):
            continue
        if complete and not hit_limit:
            env = items[0].get("environment", "development")
            service = next((item.get("service") for item in items if item.get("service")), None)
            session = next(
                (item.get("session_id") for item in items if item.get("session_id")), None
            )
            try:
                ingest(
                    db,
                    pid,
                    TraceIn(
                        trace_id=tid,
                        environment=env,
                        service=service,
                        session_id=session,
                        spans=[
                            SpanIn(**{k: v for k, v in item.items() if k in SpanIn.model_fields})
                            for item in items
                        ],
                    ),
                )
            except Exception:
                db.rollback()
                continue
        else:
            reason = (
                "span_limit"
                if hit_limit
                else "multiple_roots"
                if len([i for i in items if i["parent_span_id"] is None]) > 1
                else "missing_parent"
            )
            _store_incomplete(db, pid, tid, items, reason)
        db.execute(
            delete(OtlpStagedSpan).where(
                OtlpStagedSpan.project_id == pid, OtlpStagedSpan.trace_id == tid
            )
        )
        db.commit()
        count += 1
    return count


@router.post("/otlp/v1/traces", operation_id="ingest_otlp_traces")
async def create_otlp_traces(
    request: Request,
    db: Session = Depends(get_db),  # noqa: B008
    project_id: uuid.UUID = Depends(require_project_write),  # noqa: B008
):
    from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import (
        ExportTraceServiceRequest,
        ExportTraceServiceResponse,
    )

    rejected = 0
    content_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    if content_type != "application/x-protobuf":
        raise ApiError(
            415, "unsupported_media_type", "OTLP ingestion requires application/x-protobuf."
        )
    body = await request.body()
    if request.headers.get("content-encoding", "").lower() == "gzip":
        try:
            body = zlib_decompressor(body)
        except OverflowError:
            raise ApiError(
                413, "payload_too_large", "Decompressed OTLP request exceeds 4 MiB."
            ) from None
        except Exception:
            # Some ASGI servers decode gzip while retaining the content-encoding header.
            # Accept that only when the body is already valid protobuf.
            try:
                ExportTraceServiceRequest.FromString(body)
            except DecodeError:
                raise ApiError(400, "invalid_protobuf", "OTLP request is invalid.") from None
    elif request.headers.get("content-encoding") not in (None, "", "identity"):
        raise ApiError(
            415, "unsupported_content_encoding", "Only gzip content encoding is supported."
        )
    if len(body) > 4 * 1024 * 1024:
        raise ApiError(413, "payload_too_large", "Decompressed OTLP request exceeds 4 MiB.")
    message = ExportTraceServiceRequest()
    try:
        message.ParseFromString(body)
    except DecodeError:
        raise ApiError(400, "invalid_protobuf", "OTLP request is invalid.") from None
    for resource_spans in message.resource_spans:
        resource = (
            _attrs(resource_spans.resource.attributes)
            if resource_spans.HasField("resource")
            else {}
        )
        for scope_spans in resource_spans.scope_spans:
            for raw in scope_spans.spans:
                mapped = _mapped_span(raw, resource, "development")
                if mapped is None:
                    rejected += 1
                    continue
                trace_id = raw.trace_id.hex()
                # Lock the project row to make project staging bound and trace cap atomic.
                from tracepilot_api.models import Project

                db.scalar(select(Project.id).where(Project.id == project_id).with_for_update())
                duplicate = db.scalar(
                    select(OtlpStagedSpan.id).where(
                        OtlpStagedSpan.project_id == project_id,
                        OtlpStagedSpan.trace_id == trace_id,
                        OtlpStagedSpan.span_id == mapped["span_id"],
                    )
                )
                if duplicate:
                    db.rollback()
                    continue
                total = (
                    db.scalar(
                        select(func.count())
                        .select_from(OtlpStagedSpan)
                        .where(OtlpStagedSpan.project_id == project_id)
                    )
                    or 0
                )
                from tracepilot_api.config import get_settings

                if total >= get_settings().otlp_max_staged_spans_per_project:
                    DROPPED.labels("otlp_staging_full").inc()
                    raise ApiError(429, "staging_full", "OTLP staging capacity is full.")
                trace_count = (
                    db.scalar(
                        select(func.count())
                        .select_from(OtlpStagedSpan)
                        .where(
                            OtlpStagedSpan.project_id == project_id,
                            OtlpStagedSpan.trace_id == trace_id,
                        )
                    )
                    or 0
                )
                if trace_count >= 100:
                    DROPPED.labels("span_limit").inc()
                    db.execute(
                        update(OtlpStagedSpan)
                        .where(
                            OtlpStagedSpan.project_id == project_id,
                            OtlpStagedSpan.trace_id == trace_id,
                        )
                        .values(span_limit_hit=True)
                    )
                    db.commit()
                    rejected += 1
                    continue
                stmt = (
                    insert(OtlpStagedSpan)
                    .values(
                        project_id=project_id,
                        trace_id=trace_id,
                        span_id=mapped["span_id"],
                        payload=mapped,
                    )
                    .on_conflict_do_nothing(index_elements=["project_id", "trace_id", "span_id"])
                )
                inserted = getattr(db.execute(stmt), "rowcount", 0)
                db.commit()
                if not inserted:
                    continue
    finalize_staged(db, project_id=project_id, max_traces=10)
    INGEST_TRACES.labels("otlp", "rejected" if rejected else "created").inc()
    INGEST_SPANS.labels("otlp").inc(
        max(
            0,
            sum(
                len(scope.spans)
                for resource in message.resource_spans
                for scope in resource.scope_spans
            )
            - rejected,
        )
    )
    INGEST_DURATION.labels("otlp").observe(0)
    response = ExportTraceServiceResponse()
    if rejected:
        response.partial_success.rejected_spans = rejected
        response.partial_success.error_message = (
            "Some spans were rejected by validation or staging limits."
        )
    return ResponseMessage(response.SerializeToString(), media_type="application/x-protobuf")


def zlib_decompressor(data: bytes) -> bytes:
    decoder = zlib.decompressobj(16 + zlib.MAX_WBITS)
    result = decoder.decompress(data, 4 * 1024 * 1024 + 1)
    if len(result) > 4 * 1024 * 1024 or decoder.unconsumed_tail:
        raise OverflowError("decompressed body too large")
    result += decoder.flush(4 * 1024 * 1024 + 1 - len(result))
    if len(result) > 4 * 1024 * 1024 or not decoder.eof:
        raise OverflowError("decompressed body too large")
    return result


from fastapi import Response as ResponseMessage  # noqa: E402
