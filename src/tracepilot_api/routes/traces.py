import base64
import hashlib
import json
import re
import time
import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy import func, or_, select, tuple_
from sqlalchemy.orm import Session

from tracepilot_api.db import get_db
from tracepilot_api.errors import ApiError
from tracepilot_api.metrics import INGEST_DURATION, INGEST_SPANS, INGEST_TRACES
from tracepilot_api.models import Project, Span, Trace, TraceSnapshot
from tracepilot_api.schemas import (
    IngestResult,
    ProjectOut,
    SessionDetail,
    SessionList,
    SessionSummary,
    SpanOut,
    TraceDetail,
    TraceIn,
    TraceList,
    TraceSummary,
)
from tracepilot_api.security import require, require_project, require_project_write
from tracepilot_api.services.ingest import duration_ms, ingest

router = APIRouter(prefix="/v1", tags=["traces"])


def _filters(values: dict) -> str:
    packed = json.dumps(values, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(packed.encode()).hexdigest()[:16]


def _cursor_encode(started_at: datetime, identity: str, fingerprint: str) -> str:
    data = {
        "at": started_at.astimezone(UTC).isoformat(timespec="microseconds"),
        "id": identity,
        "f": fingerprint,
    }
    return (
        base64.urlsafe_b64encode(json.dumps(data, separators=(",", ":")).encode())
        .decode()
        .rstrip("=")
    )


def _cursor_decode(cursor: str | None, fingerprint: str) -> tuple[datetime, str] | None:
    if not cursor:
        return None
    try:
        raw = base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4))
        obj = json.loads(raw)
        at, identity = datetime.fromisoformat(obj["at"]), obj["id"]
        if obj["f"] != fingerprint or at.tzinfo is None or not isinstance(identity, str):
            raise ValueError
        return at.astimezone(UTC), identity
    except Exception as exc:
        raise ApiError(400, "invalid_cursor", "Cursor is invalid for these filters.") from exc


def _aware(value: datetime | None) -> datetime | None:
    if value is not None and value.tzinfo is None:
        raise ApiError(422, "invalid_request", "Date filters must include a timezone.")
    return value.astimezone(UTC) if value else None


def _trace_item(db: Session, trace: Trace) -> TraceSummary:
    spans = db.scalars(
        select(Span).where(Span.project_id == trace.project_id, Span.trace_id == trace.trace_id)
    ).all()
    counts = [
        (s.input_tokens, s.output_tokens)
        for s in spans
        if s.input_tokens is not None or s.output_tokens is not None
    ]
    total = sum((i or 0) + (o or 0) for i, o in counts) if counts else None
    return TraceSummary(
        trace_id=trace.trace_id,
        name=trace.name,
        environment=trace.environment,
        status=trace.status,
        started_at=trace.started_at,
        ended_at=trace.ended_at,
        duration_ms=duration_ms(trace.started_at, trace.ended_at),
        span_count=trace.span_count,
        session_id=trace.session_id,
        total_tokens=total,
        service=trace.service,
        incomplete=trace.incomplete,
        incomplete_reason=trace.incomplete_reason,
    )


@router.post("/traces", response_model=IngestResult, operation_id="ingest_trace")
async def create_trace(
    payload: TraceIn,
    response: Response,
    db: Session = Depends(get_db),  # noqa: B008
    project_id: uuid.UUID = Depends(require_project_write),  # noqa: B008
):
    started = time.perf_counter()
    try:
        created = ingest(db, project_id, payload)
    except ApiError as exc:
        INGEST_TRACES.labels("single", "conflict" if exc.status == 409 else "invalid").inc()
        raise
    INGEST_TRACES.labels("single", "created" if created else "duplicate").inc()
    INGEST_SPANS.labels("single").inc(len(payload.spans))
    INGEST_DURATION.labels("single").observe(time.perf_counter() - started)
    response.status_code = 201 if created else 200
    return IngestResult(trace_id=payload.trace_id, created=created)


@router.get("/traces", response_model=TraceList, operation_id="list_traces")
def list_traces(
    q: str | None = Query(None, max_length=128),
    status: str | None = Query(None, pattern="^(ok|error)$"),
    model: str | None = Query(None, max_length=128),
    service: str | None = Query(None, max_length=64),
    provider: str | None = Query(None, max_length=64),
    prompt_version: str | None = Query(None, max_length=128),
    min_duration_ms: float | None = Query(None, ge=0),
    environment: str | None = Query(None, max_length=32),
    session_id: str | None = Query(None, max_length=128),
    incomplete: bool | None = None,
    start_from: datetime | None = None,
    start_to: datetime | None = None,
    limit: int = Query(20, ge=1, le=100),
    cursor: str | None = None,
    db: Session = Depends(get_db),  # noqa: B008
    project_id: uuid.UUID = Depends(require_project),  # noqa: B008
    _permission=Depends(require("traces:read")),  # noqa: B008
):
    start_from, start_to = _aware(start_from), _aware(start_to)
    f = {
        "q": q,
        "status": status,
        "model": model,
        "service": service,
        "provider": provider,
        "prompt_version": prompt_version,
        "min_duration_ms": min_duration_ms,
        "environment": environment,
        "session_id": session_id,
        "incomplete": incomplete,
        "start_from": start_from,
        "start_to": start_to,
    }
    fp = _filters(f)
    query = select(Trace).where(Trace.project_id == project_id)
    if status:
        query = query.where(Trace.status == status)
    if model:
        query = query.where(
            select(Span.span_id)
            .where(
                Span.project_id == project_id, Span.trace_id == Trace.trace_id, Span.model == model
            )
            .exists()
        )
    if service:
        query = query.where(Trace.service == service)
    for field, value in (("provider", provider), ("prompt_version", prompt_version)):
        if value:
            query = query.where(
                select(Span.span_id)
                .where(
                    Span.project_id == project_id,
                    Span.trace_id == Trace.trace_id,
                    getattr(Span, field) == value,
                )
                .exists()
            )
    if min_duration_ms is not None:
        query = query.where(Trace.duration_ms >= min_duration_ms)
    if environment:
        query = query.where(Trace.environment == environment)
    if session_id:
        query = query.where(Trace.session_id == session_id)
    if incomplete is not None:
        query = query.where(Trace.incomplete == incomplete)
    if start_from:
        query = query.where(Trace.started_at >= start_from)
    if start_to:
        query = query.where(Trace.started_at < start_to)
    if q:
        if re.fullmatch(r"[0-9a-f]{32}", q):
            query = query.where(Trace.trace_id == q)
        else:
            pattern = (
                "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_").lower() + "%"
            )
            query = query.where(
                or_(
                    func.lower(Trace.name).like(pattern, escape="\\"),
                    select(Span.span_id)
                    .where(
                        Span.project_id == project_id,
                        Span.trace_id == Trace.trace_id,
                        func.lower(Span.name).like(pattern, escape="\\"),
                    )
                    .exists(),
                )
            )
    decoded = _cursor_decode(cursor, fp)
    if decoded:
        query = query.where(tuple_(Trace.started_at, Trace.trace_id) < decoded)
    rows = list(
        db.scalars(query.order_by(Trace.started_at.desc(), Trace.trace_id.desc()).limit(limit + 1))
    )
    more = len(rows) > limit
    rows = rows[:limit]
    next_cursor = (
        _cursor_encode(rows[-1].started_at, rows[-1].trace_id, fp) if more and rows else None
    )
    return TraceList(items=[_trace_item(db, t) for t in rows], next_cursor=next_cursor)


@router.get("/traces/{trace_id}", response_model=TraceDetail, operation_id="get_trace")
def get_trace(
    trace_id: str,
    db: Session = Depends(get_db),  # noqa: B008
    project_id: uuid.UUID = Depends(require_project),  # noqa: B008
    _permission=Depends(require("traces:read")),  # noqa: B008
):
    if not re.fullmatch(r"[0-9a-f]{32}", trace_id) or set(trace_id) == {"0"}:
        raise ApiError(404, "not_found", "Trace not found.")
    trace = db.get(Trace, (project_id, trace_id))
    if trace is None:
        raise ApiError(404, "not_found", "Trace not found.")
    spans = db.scalars(
        select(Span)
        .where(Span.project_id == project_id, Span.trace_id == trace_id)
        .order_by(Span.started_at, Span.span_id)
    ).all()
    return TraceDetail(
        **_trace_item(db, trace).model_dump(),
        spans=[
            SpanOut(
                span_id=s.span_id,
                parent_span_id=s.parent_span_id,
                name=s.name,
                kind=s.kind,
                status=s.status,
                started_at=s.started_at,
                ended_at=s.ended_at,
                duration_ms=duration_ms(s.started_at, s.ended_at),
                model=s.model,
                input_tokens=s.input_tokens,
                output_tokens=s.output_tokens,
                error_type=s.error_type,
                provider=s.provider,
                prompt_version=s.prompt_version,
                cached_input_tokens=s.cached_input_tokens,
            )
            for s in spans
        ],
        snapshot=(
            {"id": str(snapshot.id), "expires_at": snapshot.expires_at}
            if (
                snapshot := db.scalar(
                    select(TraceSnapshot)
                    .where(
                        TraceSnapshot.project_id == project_id, TraceSnapshot.trace_id == trace_id
                    )
                    .order_by(TraceSnapshot.created_at.desc())
                    .limit(1)
                )
            )
            is not None
            else None
        ),
    )


def _session_data(db: Session, project_id: uuid.UUID, sid: str):
    traces = list(
        db.scalars(select(Trace).where(Trace.project_id == project_id, Trace.session_id == sid))
    )
    if not traces:
        return None
    all_spans = [
        s
        for t in traces
        for s in db.scalars(
            select(Span).where(Span.project_id == project_id, Span.trace_id == t.trace_id)
        )
    ]
    ins = [s.input_tokens for s in all_spans if s.input_tokens is not None]
    outs = [s.output_tokens for s in all_spans if s.output_tokens is not None]
    known = bool(ins or outs)
    first, last = min(t.started_at for t in traces), max(t.ended_at for t in traces)
    return SessionSummary(
        session_id=sid,
        trace_count=len(traces),
        error_count=sum(t.status == "error" for t in traces),
        first_started_at=first,
        last_ended_at=last,
        duration_ms=duration_ms(first, last),
        input_tokens=sum(ins) if ins else (0 if known else None),
        output_tokens=sum(outs) if outs else (0 if known else None),
        total_tokens=sum(ins) + sum(outs) if known else None,
        environments=sorted({t.environment for t in traces}),
    )


@router.get("/sessions", response_model=SessionList, operation_id="list_sessions")
def list_sessions(
    environment: str | None = None,
    start_from: datetime | None = None,
    start_to: datetime | None = None,
    limit: int = Query(20, ge=1, le=100),
    cursor: str | None = None,
    db: Session = Depends(get_db),  # noqa: B008
    project_id: uuid.UUID = Depends(require_project),  # noqa: B008
    _permission=Depends(require("traces:read")),  # noqa: B008
):
    start_from, start_to = _aware(start_from), _aware(start_to)
    fp = _filters({"environment": environment, "start_from": start_from, "start_to": start_to})
    query = select(Trace.session_id).where(
        Trace.project_id == project_id, Trace.session_id.is_not(None)
    )
    if environment:
        query = query.where(Trace.environment == environment)
    if start_from:
        query = query.where(Trace.started_at >= start_from)
    if start_to:
        query = query.where(Trace.started_at < start_to)
    ids = {sid for sid in db.scalars(query.distinct()) if sid is not None}
    summaries = [(_session_data(db, project_id, sid)) for sid in ids]
    summaries = [s for s in summaries if s]
    summaries.sort(key=lambda s: (s.last_ended_at, s.session_id), reverse=True)
    decoded = _cursor_decode(cursor, fp)
    if decoded:
        summaries = [s for s in summaries if (s.last_ended_at, s.session_id) < decoded]
    page = summaries[: limit + 1]
    more = len(page) > limit
    page = page[:limit]
    return SessionList(
        items=page,
        next_cursor=_cursor_encode(page[-1].last_ended_at, page[-1].session_id, fp)
        if more and page
        else None,
    )


@router.get("/sessions/{session_id}", response_model=SessionDetail, operation_id="get_session")
def get_session(
    session_id: str,
    db: Session = Depends(get_db),  # noqa: B008
    project_id: uuid.UUID = Depends(require_project),  # noqa: B008
    _permission=Depends(require("traces:read")),  # noqa: B008
):
    summary = _session_data(db, project_id, session_id)
    if not summary:
        raise ApiError(404, "not_found", "Session not found.")
    traces = db.scalars(
        select(Trace)
        .where(Trace.project_id == project_id, Trace.session_id == session_id)
        .order_by(Trace.started_at, Trace.trace_id)
    ).all()
    return SessionDetail(**summary.model_dump(), traces=[_trace_item(db, t) for t in traces])


@router.get("/project", response_model=ProjectOut, operation_id="get_project")
def get_project(
    db: Session = Depends(get_db),  # noqa: B008
    project_id: uuid.UUID = Depends(require_project),  # noqa: B008
    _permission=Depends(require("project:read")),  # noqa: B008
):
    project = db.get(Project, project_id)
    if project is None:
        raise ApiError(404, "not_found", "Project not found.")
    environments = sorted(
        set(db.scalars(select(Trace.environment).where(Trace.project_id == project_id)))
    )
    return ProjectOut(
        id=str(project.id),
        name=project.name,
        is_demo=project.is_demo,
        created_at=project.created_at,
        environments=environments,
    )
