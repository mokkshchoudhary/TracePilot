# ruff: noqa: B008
"""Opt-in encrypted content snapshots and sandboxed deterministic replays."""

import base64
import json
import re
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from tracepilot_api.db import get_db
from tracepilot_api.errors import ApiError
from tracepilot_api.models import (
    DatasetCase,
    ModelPrice,
    Project,
    ProjectRetention,
    ProjectSnapshotPolicy,
    Replay,
    Span,
    Trace,
    TraceSnapshot,
)
from tracepilot_api.routes.datasets import _audit
from tracepilot_api.security import Principal, require, require_dataset_read, require_project_write
from tracepilot_eval.cases import validate_case
from tracepilot_eval.evaluators import get as get_evaluator
from tracepilot_eval.providers.registry import get_provider

router = APIRouter(prefix="/v1", tags=["replays", "snapshots", "settings"])
_CREDENTIAL_KEY = re.compile(r"(?:password|secret|token|api[_-]?key|authorization|cookie)", re.I)
_EMAIL = re.compile(r"(?<![\w.+-])[\w.+-]{1,64}@[\w.-]+\.[A-Za-z]{2,}(?!\w)")
_PHONE = re.compile(r"(?<!\w)(?:\+?\d[\d ().-]{7,}\d)(?!\w)")
_CARD = re.compile(r"(?<!\d)(?:\d[ -]?){13,19}(?!\d)")
_IBAN = re.compile(r"\b[A-Z]{2}\d{2}[A-Z0-9]{11,30}\b", re.I)
_BEARER = re.compile(r"\bBearer\s+[A-Za-z0-9._~+/=-]{8,}", re.I)
_PRIVATE = re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----")


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PolicyIn(Strict):
    enabled: bool = False
    max_bytes: int = Field(default=16384, ge=1, le=65536)
    retention_days: int = Field(default=7, ge=1, le=30)
    redact_fields: list[str] = Field(default_factory=list, max_length=64)


class RetentionIn(Strict):
    traces_days: int = Field(default=30, ge=1, le=3650)
    snapshots_days: int = Field(default=7, ge=1, le=3650)
    run_results_days: int = Field(default=90, ge=1, le=3650)
    audit_days: int = Field(default=365, ge=1, le=3650)


class SnapshotIn(Strict):
    trace_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    content: dict
    opt_in: bool


class PreviewIn(Strict):
    trace_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    content: dict


class ReplayIn(Strict):
    source: str = "synthetic"
    case_id: uuid.UUID | None = None
    snapshot_id: uuid.UUID | None = None
    input: dict | str | None = None
    mock_responses: dict = Field(default_factory=dict)
    candidate: dict
    baseline: dict | None = None


def _snapshot_key(settings) -> bytes | None:
    if not settings.snapshot_key:
        return None
    try:
        value = base64.b64decode(
            settings.snapshot_key + "=" * (-len(settings.snapshot_key) % 4),
            altchars=b"-_",
            validate=True,
        )
    except Exception:
        return None
    return value if len(value) == 32 else None


def _required_project(db: Session, project_id: uuid.UUID | None) -> Project:
    if project_id is None:
        raise ApiError(404, "not_found", "Project not found.")
    project = db.get(Project, project_id)
    if project is None:
        raise ApiError(404, "not_found", "Project not found.")
    return project


def _luhn(value: str) -> bool:
    digits = [int(c) for c in value if c.isdigit()]
    if not 13 <= len(digits) <= 19:
        return False
    total = 0
    for index, digit in enumerate(reversed(digits)):
        if index % 2:
            digit *= 2
            if digit > 9:
                digit -= 9
        total += digit
    return total % 10 == 0


def _redact(value, fields: set[str], path=""):
    redactions: list[str] = []
    if isinstance(value, dict):
        clean = {}
        for key, item in value.items():
            key = str(key)
            if _CREDENTIAL_KEY.search(key):
                raise ApiError(422, "credentials_not_allowed", "Credentials cannot be stored.")
            if key.lower() in fields:
                clean[key] = "[REDACTED]"
                redactions.append(path + key)
            else:
                clean[key], found = _redact(item, fields, path + key + ".")
                redactions.extend(found)
        return clean, redactions
    if isinstance(value, list):
        clean_list = []
        for index, item in enumerate(value):
            result, found = _redact(item, fields, f"{path}{index}.")
            clean_list.append(result)
            redactions.extend(found)
        return clean_list, redactions
    if isinstance(value, str):
        if (
            _BEARER.search(value)
            or re.search(r"\btp_[A-Za-z0-9_-]{12,}\b", value)
            or _PRIVATE.search(value)
        ):
            raise ApiError(422, "credentials_not_allowed", "Credentials cannot be stored.")
        text = value
        for label, pattern, predicate in (
            ("email", _EMAIL, lambda _: True),
            ("card", _CARD, _luhn),
            ("iban", _IBAN, lambda _: True),
            ("phone", _PHONE, lambda _: True),
        ):

            def replace(match, current_label=label, current_predicate=predicate):
                if current_predicate(match.group(0)):
                    redactions.append(path.rstrip(".") or "content")
                    return f"[{current_label.upper()}_REDACTED]"
                return match.group(0)

            text = pattern.sub(replace, text)
        return text, redactions
    return value, redactions


def _policy(db, project_id):
    row = db.get(ProjectSnapshotPolicy, project_id)
    return row or ProjectSnapshotPolicy(
        project_id=project_id,
        enabled=False,
        max_bytes=16384,
        retention_days=7,
        redact_fields=[],
    )


@router.get("/projects/{project_id}/snapshot-policy")
def get_snapshot_policy(
    project_id: uuid.UUID,
    request: Request,
    principal: Principal = Depends(require("settings:manage")),
    db: Session = Depends(get_db),
):
    if principal.project_id and principal.project_id != project_id:
        raise ApiError(404, "not_found", "Project not found.")
    row = _policy(db, project_id)
    return {
        "enabled": row.enabled,
        "max_bytes": row.max_bytes,
        "retention_days": row.retention_days,
        "redact_fields": row.redact_fields or [],
        "storage_available": _snapshot_key(request.app.state.settings) is not None,
    }


@router.put("/projects/{project_id}/snapshot-policy")
def put_snapshot_policy(
    project_id: uuid.UUID,
    body: PolicyIn,
    request: Request,
    principal: Principal = Depends(require("settings:manage")),
    db: Session = Depends(get_db),
):
    if principal.project_id and principal.project_id != project_id:
        raise ApiError(404, "not_found", "Project not found.")
    row = _policy(db, project_id)
    if db.get(ProjectSnapshotPolicy, project_id) is None:
        db.add(row)
    row.enabled, row.max_bytes, row.retention_days, row.redact_fields = (
        body.enabled,
        body.max_bytes,
        body.retention_days,
        [x.lower() for x in body.redact_fields],
    )
    row.updated_at = datetime.now(UTC)
    project = _required_project(db, project_id)
    _audit(
        db,
        project,
        principal,
        "snapshot_policy.updated",
        "snapshot_policy",
        str(project_id),
        {"enabled": body.enabled},
    )
    db.commit()
    return {
        "enabled": row.enabled,
        "max_bytes": row.max_bytes,
        "retention_days": row.retention_days,
        "redact_fields": row.redact_fields,
        "storage_available": _snapshot_key(request.app.state.settings) is not None,
    }


@router.get("/projects/{project_id}/retention")
def get_retention(
    project_id: uuid.UUID,
    principal: Principal = Depends(require("settings:manage")),
    db: Session = Depends(get_db),
):
    if principal.project_id and principal.project_id != project_id:
        raise ApiError(404, "not_found", "Project not found.")
    row = db.get(ProjectRetention, project_id) or ProjectRetention(
        project_id=project_id,
        traces_days=30,
        snapshots_days=7,
        run_results_days=90,
        audit_days=365,
    )
    return {
        name: getattr(row, name)
        for name in ("traces_days", "snapshots_days", "run_results_days", "audit_days")
    }


@router.put("/projects/{project_id}/retention")
def put_retention(
    project_id: uuid.UUID,
    body: RetentionIn,
    principal: Principal = Depends(require("settings:manage")),
    db: Session = Depends(get_db),
):
    if principal.project_id and principal.project_id != project_id:
        raise ApiError(404, "not_found", "Project not found.")
    row = db.get(ProjectRetention, project_id)
    if row is None:
        row = ProjectRetention(project_id=project_id)
        db.add(row)
    for field, value in body.model_dump().items():
        setattr(row, field, value)
    row.updated_at = datetime.now(UTC)
    project = _required_project(db, project_id)
    _audit(db, project, principal, "retention.updated", "retention", str(project_id))
    db.commit()
    return body.model_dump()


@router.post("/trace-snapshots/preview")
def preview_snapshot(
    body: PreviewIn,
    request: Request,
    project_id: uuid.UUID = Depends(require_project_write),
    db: Session = Depends(get_db),
):
    policy = _policy(db, project_id)
    cleaned, redactions = _redact(body.content, set(policy.redact_fields or []))
    if (
        len(json.dumps(cleaned, ensure_ascii=False, separators=(",", ":")).encode())
        > policy.max_bytes
    ):
        raise ApiError(413, "payload_too_large", "Snapshot content exceeds the project limit.")
    return {"trace_id": body.trace_id, "content": cleaned, "redactions": redactions}


@router.post("/trace-snapshots", status_code=201)
def create_snapshot(
    body: SnapshotIn,
    request: Request,
    principal: Principal = Depends(require("traces:write")),
    db: Session = Depends(get_db),
):
    project_id = principal.project_id
    policy = _policy(db, project_id)
    if not policy.enabled:
        raise ApiError(409, "policy_disabled", "Snapshot storage is disabled by project policy.")
    key = _snapshot_key(request.app.state.settings)
    if key is None:
        raise ApiError(503, "snapshot_storage_disabled", "Snapshot encryption is unavailable.")
    if not body.opt_in:
        raise ApiError(422, "opt_in_required", "Explicit snapshot opt-in is required.")
    if db.get(Trace, (project_id, body.trace_id)) is None:
        raise ApiError(404, "not_found", "Trace not found.")
    cleaned, _ = _redact(body.content, set(policy.redact_fields or []))
    encoded = json.dumps(cleaned, ensure_ascii=False, separators=(",", ":")).encode()
    if len(encoded) > policy.max_bytes:
        raise ApiError(413, "payload_too_large", "Snapshot content exceeds the project limit.")
    snapshot_id = uuid.uuid4()
    nonce = __import__("secrets").token_bytes(12)
    aad = f"{project_id}:{snapshot_id}".encode()
    ciphertext = nonce + AESGCM(key).encrypt(nonce, encoded, aad)
    row = TraceSnapshot(
        id=snapshot_id,
        project_id=project_id,
        trace_id=body.trace_id,
        ciphertext=ciphertext,
        expires_at=datetime.now(UTC) + timedelta(days=policy.retention_days),
    )
    db.add(row)
    db.commit()
    return {"id": str(snapshot_id), "trace_id": body.trace_id, "expires_at": row.expires_at}


@router.get("/trace-snapshots/{snapshot_id}")
def read_snapshot(
    snapshot_id: uuid.UUID,
    request: Request,
    principal: Principal = Depends(require_dataset_read),
    db: Session = Depends(get_db),
):
    row = db.scalar(
        select(TraceSnapshot).where(
            TraceSnapshot.id == snapshot_id, TraceSnapshot.project_id == principal.project_id
        )
    )
    if row is None:
        raise ApiError(404, "not_found", "Snapshot not found.")
    if principal.kind == "key" or principal.role == "viewer":
        raise ApiError(403, "forbidden", "This account cannot read snapshot content.")
    if row.expires_at <= datetime.now(UTC):
        raise ApiError(410, "content_expired", "Snapshot content has expired.")
    key = _snapshot_key(request.app.state.settings)
    if key is None:
        raise ApiError(503, "snapshot_storage_disabled", "Snapshot encryption is unavailable.")
    try:
        content = AESGCM(key).decrypt(
            row.ciphertext[:12], row.ciphertext[12:], f"{row.project_id}:{row.id}".encode()
        )
    except Exception:
        raise ApiError(
            422, "snapshot_decryption_failed", "Snapshot content could not be decrypted."
        ) from None
    return {
        "id": str(row.id),
        "trace_id": row.trace_id,
        "expires_at": row.expires_at,
        "content": json.loads(content),
    }


class ReplayToolSandbox:
    """Resolve only exact recorded tool names; never execute external actions."""

    def __init__(self, responses, expected_tools=None):
        self.responses = responses if isinstance(responses, dict) else {}
        self.expected = {
            item.get("name"): item.get("arguments", {})
            for item in (expected_tools or [])
            if isinstance(item, dict) and isinstance(item.get("name"), str)
        }
        self.blocked = []

    def call(self, name, arguments):
        if (
            name not in self.expected
            or name not in self.responses
            or arguments != self.expected.get(name)
        ):
            reason = (
                "tool_not_recorded"
                if name not in self.expected
                else (
                    "no_recorded_response"
                    if name not in self.responses
                    else "arguments_not_recorded"
                )
            )
            self.blocked.append({"name": str(name)[:128], "reason": reason})
            raise RuntimeError("ReplayBlockedError")
        return self.responses[name]


@router.post("/traces/{trace_id}/replays", status_code=201)
def create_replay(
    trace_id: str,
    body: ReplayIn,
    request: Request,
    principal: Principal = Depends(require("replays:run")),
    db: Session = Depends(get_db),
):
    original = db.get(Trace, (principal.project_id, trace_id))
    if original is None:
        raise ApiError(404, "not_found", "Trace not found.")
    if body.source not in {"synthetic", "case", "snapshot"}:
        raise ApiError(422, "invalid_source", "Replay source is invalid.")
    source_id = None
    tool_responses: Any = body.mock_responses
    expected_tools: Any = []
    if body.source == "case":
        case = (
            db.scalar(
                select(DatasetCase).where(
                    DatasetCase.id == body.case_id, DatasetCase.project_id == principal.project_id
                )
            )
            if body.case_id
            else None
        )
        if case is None:
            raise ApiError(404, "not_found", "Dataset case not found.")
        source_id = str(case.id)
        raw_case = {
            "external_id": case.external_id,
            "task": case.task,
            "input": case.input,
            "reference_answer": case.reference_answer,
            "expected_tools": case.expected_tools or [],
            "expected_label": case.expected_label,
            "metadata": case.metadata_json or {},
        }
        expected_tools = raw_case["expected_tools"]
        tool_responses = (case.metadata_json or {}).get("mock_responses", tool_responses)
    elif body.source == "snapshot":
        row = (
            db.scalar(
                select(TraceSnapshot).where(
                    TraceSnapshot.id == body.snapshot_id,
                    TraceSnapshot.project_id == principal.project_id,
                )
            )
            if body.snapshot_id
            else None
        )
        if row is None:
            raise ApiError(404, "not_found", "Snapshot not found.")
        if row.expires_at <= datetime.now(UTC):
            raise ApiError(410, "content_expired", "Snapshot content has expired.")
        source_id = str(row.id)
        key = _snapshot_key(request.app.state.settings)
        if key is None:
            raise ApiError(503, "snapshot_storage_disabled", "Snapshot encryption is unavailable.")
        try:
            content = json.loads(
                AESGCM(key).decrypt(
                    row.ciphertext[:12], row.ciphertext[12:], f"{row.project_id}:{row.id}".encode()
                )
            )
        except Exception:
            raise ApiError(
                422, "snapshot_decryption_failed", "Snapshot content could not be decrypted."
            ) from None
        raw_case = {
            "external_id": "snapshot-" + str(row.id),
            "task": "customer_support",
            "input": content.get("input", content),
            "expected_tools": [],
            "metadata": {},
            "reference_answer": content.get("output"),
        }
        tool_responses = content.get("tool_results", {})
        if isinstance(tool_responses, dict):
            expected_tools = [
                {
                    "name": name,
                    "arguments": value.get("arguments", {}) if isinstance(value, dict) else {},
                }
                for name, value in tool_responses.items()
            ]
    else:
        if body.input is None:
            raise ApiError(
                422, "synthetic_input_required", "A manually supplied sanitised input is required."
            )
        raw_case = {
            "external_id": "replay-" + uuid.uuid4().hex[:12],
            "task": "customer_support",
            "input": body.input if isinstance(body.input, dict) else {"text": body.input},
            "expected_tools": [],
            "metadata": {},
        }
    evaluation_case, errors = validate_case(raw_case)
    if evaluation_case is None:
        raise ApiError(422, "invalid_replay_case", "; ".join(errors))
    sandbox = ReplayToolSandbox(tool_responses, expected_tools)
    candidate = body.candidate
    model = candidate.get("model", "mock-medium")
    if candidate.get("provider", "mock") != "mock":
        raise ApiError(
            422, "replay_provider_blocked", "Replay model calls must use the mock provider."
        )
    recorded_spans = db.scalars(
        select(Span)
        .where(Span.project_id == principal.project_id, Span.trace_id == trace_id)
        .order_by(Span.started_at.desc())
    ).all()
    recorded = next(
        (span for span in recorded_spans if span.model or span.prompt_version),
        recorded_spans[0] if recorded_spans else None,
    )
    baseline = body.baseline or (
        {"provider": "mock", "model": recorded.model, "prompt_ref": recorded.prompt_version}
        if recorded and (recorded.model or recorded.prompt_version)
        else None
    )
    try:
        output = get_provider("mock").generate(
            evaluation_case,
            str(candidate.get("prompt", candidate.get("prompt_ref", ""))),
            model,
            candidate.get("params", {}),
        )
        calls = []
        for call in output.tool_calls:
            try:
                calls.append(
                    {"name": call.name, "response": sandbox.call(call.name, call.arguments)}
                )
            except RuntimeError:
                calls.append({"name": call.name, "blocked": True})
    except Exception:
        output, calls = None, []
    score_result = (
        get_evaluator("task_completion").evaluate(evaluation_case, output)
        if output is not None
        else None
    )
    score = score_result.score if score_result else None
    price = db.scalar(
        select(ModelPrice)
        .where(
            ModelPrice.organization_id
            == _required_project(db, principal.project_id).organization_id,
            ModelPrice.provider == "mock",
            ModelPrice.model == model,
            ModelPrice.effective_from <= datetime.now(UTC),
        )
        .order_by(ModelPrice.effective_from.desc())
        .limit(1)
    )
    if (
        price is not None
        and price.effective_to is not None
        and price.effective_to <= datetime.now(UTC)
    ):
        price = None
    estimated_cost = Decimal("0")
    if output is not None and price is not None:
        estimated_cost = (
            Decimal(output.input_tokens) * price.input_per_million
            + Decimal(output.output_tokens) * price.output_per_million
        ) / Decimal(1_000_000)
    now = datetime.now(UTC)
    replay_trace_id = uuid.uuid4().hex
    root_id, child_id = uuid.uuid4().hex[:16], uuid.uuid4().hex[:16]
    elapsed = (output.latency_ms if output else 1.0) / 1000
    root_name = "replay." + original.name[:119]
    # The replay trace is created atomically with its child span and replay record.
    payload_digest = (
        __import__("hashlib").sha256(f"{replay_trace_id}:{source_id}".encode()).hexdigest()
    )
    trace = Trace(
        project_id=principal.project_id,
        trace_id=replay_trace_id,
        environment="replay",
        name=root_name,
        started_at=now,
        ended_at=now + timedelta(seconds=elapsed),
        status="ok" if output else "error",
        payload_digest=payload_digest,
        span_count=2,
        replay_of_trace_id=trace_id,
    )
    db.add(trace)
    db.flush()
    db.add_all(
        [
            Span(
                project_id=principal.project_id,
                trace_id=replay_trace_id,
                span_id=root_id,
                name=root_name,
                kind="internal",
                started_at=trace.started_at,
                ended_at=trace.ended_at,
                status=trace.status,
            ),
            Span(
                project_id=principal.project_id,
                trace_id=replay_trace_id,
                span_id=child_id,
                parent_span_id=root_id,
                name="replay.generate",
                kind="llm",
                started_at=trace.started_at,
                ended_at=trace.ended_at,
                status=trace.status,
                model=model,
                provider="mock",
                prompt_version=str(candidate.get("prompt_ref", "manual"))[:128],
                input_tokens=output.input_tokens if output else None,
                output_tokens=output.output_tokens if output else None,
                error_type=None if output else "ReplayError",
            ),
        ]
    )
    db.flush()
    record = Replay(
        project_id=principal.project_id,
        original_trace_id=trace_id,
        replay_trace_id=replay_trace_id,
        source_type=body.source,
        source_id=source_id,
        candidate=candidate,
        baseline=baseline,
        outcome={
            "text": output.text if output else None,
            "duration_ms": elapsed * 1000,
            "status": trace.status,
            "input_tokens": output.input_tokens if output else None,
            "output_tokens": output.output_tokens if output else None,
            "estimated_cost": str(estimated_cost.quantize(Decimal("0.000001")))
            if price is not None
            else None,
            "evaluator_scores": {"task_completion": score} if score is not None else {},
            "score_changes": {
                "task_completion": None if score is None else {"candidate": score, "baseline": None}
            },
            "tool_calls": calls,
        },
        blocked_tool_calls=sandbox.blocked,
        status=trace.status,
    )
    db.add(record)
    project = _required_project(db, principal.project_id)
    _audit(
        db, project, principal, "replay.created", "replay", str(record.id), {"source": body.source}
    )
    db.commit()
    return replay_out(db, record)


def replay_out(db, record):
    original = (
        db.get(Trace, (record.project_id, record.original_trace_id))
        if record.original_trace_id
        else None
    )
    spans = (
        db.scalars(
            select(Span)
            .where(Span.project_id == record.project_id, Span.trace_id == original.trace_id)
            .order_by(Span.started_at)
        )
        if original
        else []
    )
    llm = next((span for span in spans if span.kind == "llm"), None)
    return {
        "id": str(record.id),
        "status": record.status,
        "source": record.source_type,
        "original": {
            "status": "available" if original else "expired",
            "trace_id": record.original_trace_id,
            "model": llm.model if llm else None,
            "prompt_ref": llm.prompt_version if llm else None,
            "duration_ms": original.duration_ms if original else None,
            "status_value": original.status if original else None,
            "input_tokens": llm.input_tokens if llm else None,
            "output_tokens": llm.output_tokens if llm else None,
        },
        "candidate": record.candidate,
        "baseline": record.baseline,
        "outcome": record.outcome,
        "blocked_tool_calls": record.blocked_tool_calls,
        "replay_trace_id": record.replay_trace_id,
        "created_at": record.created_at,
    }


@router.get("/replays/{replay_id}")
def get_replay(
    replay_id: uuid.UUID,
    principal: Principal = Depends(require_dataset_read),
    db: Session = Depends(get_db),
):
    row = db.scalar(
        select(Replay).where(Replay.id == replay_id, Replay.project_id == principal.project_id)
    )
    if row is None:
        raise ApiError(404, "not_found", "Replay not found.")
    return replay_out(db, row)


@router.get("/traces/{trace_id}/replays")
def list_replays(
    trace_id: str,
    principal: Principal = Depends(require_dataset_read),
    db: Session = Depends(get_db),
):
    rows = db.scalars(
        select(Replay)
        .where(Replay.project_id == principal.project_id, Replay.original_trace_id == trace_id)
        .order_by(Replay.created_at.desc())
        .limit(100)
    ).all()
    return {"items": [replay_out(db, row) for row in rows]}
