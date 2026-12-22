import hashlib
import json
import uuid
from datetime import UTC

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from tracepilot_api.errors import ApiError
from tracepilot_api.models import Span, Trace
from tracepilot_api.schemas import TraceIn


def validate_tree(payload: TraceIn) -> None:
    spans = payload.spans
    by_id = {s.span_id: s for s in spans}
    if len(by_id) != len(spans):
        raise ApiError(422, "invalid_trace", "Span IDs must be unique.")
    if any(s.ended_at < s.started_at for s in spans):
        raise ApiError(422, "invalid_trace", "Span end times must not precede start times.")
    if any(
        s.cached_input_tokens is not None
        and (s.input_tokens is None or s.cached_input_tokens > s.input_tokens)
        for s in spans
    ):
        raise ApiError(
            422,
            "invalid_trace",
            "Cached input tokens require an input token count and cannot exceed it.",
        )
    roots = [s for s in spans if s.parent_span_id is None]
    if len(roots) != 1:
        raise ApiError(422, "invalid_trace", "A trace must have exactly one root span.")
    if any(s.parent_span_id is not None and s.parent_span_id not in by_id for s in spans):
        raise ApiError(422, "invalid_trace", "Every parent span must exist in the trace.")
    root_id = roots[0].span_id
    children: dict[str, list[str]] = {sid: [] for sid in by_id}
    for span in spans:
        if span.parent_span_id is not None:
            children[span.parent_span_id].append(span.span_id)
    seen: set[str] = set()
    active: set[str] = set()

    def walk(node: str) -> None:
        if node in active:
            raise ApiError(422, "invalid_trace", "Span relationships must not contain cycles.")
        if node in seen:
            return
        active.add(node)
        for child in children[node]:
            walk(child)
        active.remove(node)
        seen.add(node)

    walk(root_id)
    if len(seen) != len(spans):
        raise ApiError(422, "invalid_trace", "All spans must be connected to the root.")


def _time(value):
    return value.astimezone(UTC).isoformat(timespec="microseconds").replace("+00:00", "Z")


def canonical_digest(payload: TraceIn) -> str:
    data: dict[str, object] = {
        "trace_id": payload.trace_id,
        "environment": payload.environment,
        "spans": [],
    }
    if payload.session_id is not None:
        data["session_id"] = payload.session_id
    if payload.service is not None:
        data["service"] = payload.service
    span_data: list[dict[str, object]] = []
    data["spans"] = span_data
    for s in sorted(payload.spans, key=lambda x: x.span_id):
        item = {
            "span_id": s.span_id,
            "parent_span_id": s.parent_span_id,
            "name": s.name,
            "kind": s.kind,
            "started_at": _time(s.started_at),
            "ended_at": _time(s.ended_at),
            "status": s.status,
            "model": s.model,
            "input_tokens": s.input_tokens,
            "output_tokens": s.output_tokens,
            "error_type": s.error_type,
        }
        for field in ("provider", "prompt_version", "cached_input_tokens"):
            value = getattr(s, field)
            if value is not None:
                item[field] = value
        span_data.append(item)
    return hashlib.sha256(
        json.dumps(data, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def ingest(db: Session, project_id: uuid.UUID, payload: TraceIn) -> bool:
    validate_tree(payload)
    root = next(s for s in payload.spans if s.parent_span_id is None)
    digest = canonical_digest(payload)
    trace = Trace(
        project_id=project_id,
        trace_id=payload.trace_id,
        environment=payload.environment,
        name=root.name,
        started_at=root.started_at,
        ended_at=root.ended_at,
        status=root.status,
        payload_digest=digest,
        session_id=payload.session_id,
        service=payload.service,
        span_count=len(payload.spans),
        incomplete=False,
        incomplete_reason=None,
    )
    stmt = (
        insert(Trace)
        .values(
            **{
                c.name: getattr(trace, c.name)
                for c in Trace.__table__.columns
                if c.name not in {"created_at", "duration_ms"}
            }
        )
        .on_conflict_do_nothing(index_elements=["project_id", "trace_id"])
        .returning(Trace.trace_id)
    )
    try:
        created = db.execute(stmt).scalar_one_or_none() is not None
        if created:
            db.add_all(
                [
                    Span(
                        project_id=project_id,
                        trace_id=payload.trace_id,
                        span_id=s.span_id,
                        parent_span_id=s.parent_span_id,
                        name=s.name,
                        kind=s.kind,
                        started_at=s.started_at,
                        ended_at=s.ended_at,
                        status=s.status,
                        model=s.model,
                        input_tokens=s.input_tokens,
                        output_tokens=s.output_tokens,
                        error_type=s.error_type,
                        provider=s.provider,
                        prompt_version=s.prompt_version,
                        cached_input_tokens=s.cached_input_tokens,
                    )
                    for s in payload.spans
                ]
            )
            db.commit()
            return True
        stored = db.scalar(
            select(Trace).where(Trace.project_id == project_id, Trace.trace_id == payload.trace_id)
        )
        db.rollback()
        if stored and stored.payload_digest == digest:
            return False
        raise ApiError(409, "trace_conflict", "This trace ID already exists with different data.")
    except ApiError:
        raise
    except Exception:
        db.rollback()
        raise


def duration_ms(start, end) -> float:
    return round((end - start).total_seconds() * 1000, 3)
