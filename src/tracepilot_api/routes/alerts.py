# ruff: noqa: B008
"""Project-scoped alert rules, incident actions and in-app notifications."""

import uuid
from datetime import UTC, datetime
from decimal import Decimal
from typing import Literal

from fastapi import APIRouter, Depends, Query
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tracepilot_api.db import get_db
from tracepilot_api.errors import ApiError
from tracepilot_api.models import AlertEvaluation, AlertRule, Incident, Notification, Project
from tracepilot_api.security import Principal, require, require_project
from tracepilot_api.services.identity import record_audit

router = APIRouter(tags=["alerts and incidents"])
METRICS = {"error_rate", "latency_p95", "daily_spend", "evaluation_quality", "repeated_tool_calls"}


class RuleCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=128)
    metric: str
    comparator: str
    threshold: Decimal = Field(max_digits=18, decimal_places=6)
    window_minutes: int = Field(default=60, ge=5, le=1440)
    min_samples: int = Field(default=1, ge=1)
    cooldown_minutes: int = Field(default=0, ge=0)
    environment: str | None = Field(default=None, max_length=32)
    enabled: bool = True
    notify_webhook: bool = False

    def checked(self):
        if self.metric not in METRICS or self.comparator not in {"gt", "lt"}:
            raise ApiError(422, "invalid_alert_rule", "Metric or comparator is not supported.")


class RulePatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str | None = Field(default=None, min_length=1, max_length=128)
    metric: str | None = None
    comparator: str | None = None
    threshold: Decimal | None = Field(default=None, max_digits=18, decimal_places=6)
    window_minutes: int | None = Field(default=None, ge=5, le=1440)
    min_samples: int | None = Field(default=None, ge=1)
    cooldown_minutes: int | None = Field(default=None, ge=0)
    environment: str | None = Field(default=None, max_length=32)
    enabled: bool | None = None
    notify_webhook: bool | None = None


class MuteIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    until: AwareDatetime


class RuleOut(BaseModel):
    id: uuid.UUID
    project_id: uuid.UUID
    name: str
    metric: Literal[
        "error_rate", "latency_p95", "daily_spend", "evaluation_quality", "repeated_tool_calls"
    ]
    comparator: Literal["gt", "lt"]
    threshold: str
    window_minutes: int
    min_samples: int
    cooldown_minutes: int
    environment: str | None
    enabled: bool
    muted_until: datetime | None
    notify_webhook: bool
    created_by: uuid.UUID | None
    created_at: datetime
    updated_at: datetime


class EvaluationOut(BaseModel):
    id: uuid.UUID
    rule_id: uuid.UUID
    evaluated_at: datetime
    window_start: datetime
    window_end: datetime
    value: str | None
    samples: int
    breached: bool
    outcome: Literal["ok", "breach", "insufficient_samples", "muted", "error"]


class IncidentOut(BaseModel):
    id: uuid.UUID
    project_id: uuid.UUID
    rule_id: uuid.UUID
    rule_name: str
    previous_incident_id: uuid.UUID | None
    status: Literal["open", "acknowledged", "resolved"]
    opened_at: datetime
    acknowledged_at: datetime | None
    acknowledged_by: uuid.UUID | None
    resolved_at: datetime | None
    resolved_reason: Literal["recovered", "manual"] | None
    last_value: str | None
    peak_value: str | None
    breach_count: int


class IncidentDetailOut(IncidentOut):
    evaluations: list[EvaluationOut]


class RulePage(BaseModel):
    items: list[RuleOut]
    next_cursor: str | None


class EvaluationPage(BaseModel):
    items: list[EvaluationOut]
    next_cursor: str | None


class IncidentPage(BaseModel):
    items: list[IncidentOut]
    next_cursor: str | None


class NotificationOut(BaseModel):
    id: uuid.UUID
    incident_id: uuid.UUID
    event: Literal["opened", "reopened", "resolved"]
    created_at: datetime
    read_at: datetime | None


class NotificationPage(BaseModel):
    items: list[NotificationOut]
    unread_count: int
    next_cursor: str | None


def _rule_out(r):
    return {
        "id": str(r.id),
        "project_id": str(r.project_id),
        "name": r.name,
        "metric": r.metric,
        "comparator": r.comparator,
        "threshold": str(r.threshold),
        "window_minutes": r.window_minutes,
        "min_samples": r.min_samples,
        "cooldown_minutes": r.cooldown_minutes,
        "environment": r.environment,
        "enabled": r.enabled,
        "muted_until": r.muted_until,
        "notify_webhook": r.notify_webhook,
        "created_by": str(r.created_by) if r.created_by else None,
        "created_at": r.created_at,
        "updated_at": r.updated_at,
    }


def _evaluation_out(e):
    return {
        "id": str(e.id),
        "rule_id": str(e.rule_id),
        "evaluated_at": e.evaluated_at,
        "window_start": e.window_start,
        "window_end": e.window_end,
        "value": str(e.value) if e.value is not None else None,
        "samples": e.samples,
        "breached": e.breached,
        "outcome": e.outcome,
    }


def _incident_out(db, item):
    rule = db.get(AlertRule, item.rule_id)
    return {
        "id": str(item.id),
        "project_id": str(item.project_id),
        "rule_id": str(item.rule_id),
        "rule_name": rule.name if rule else "Unavailable",
        "previous_incident_id": str(item.previous_incident_id)
        if item.previous_incident_id
        else None,
        "status": item.status,
        "opened_at": item.opened_at,
        "acknowledged_at": item.acknowledged_at,
        "acknowledged_by": str(item.acknowledged_by) if item.acknowledged_by else None,
        "resolved_at": item.resolved_at,
        "resolved_reason": item.resolved_reason,
        "last_value": str(item.last_value) if item.last_value is not None else None,
        "peak_value": str(item.peak_value) if item.peak_value is not None else None,
        "breach_count": item.breach_count,
    }


def _rule(db, project_id, rule_id):
    row = db.scalar(
        select(AlertRule).where(AlertRule.id == rule_id, AlertRule.project_id == project_id)
    )
    if row is None:
        raise ApiError(404, "not_found", "Alert rule not found.")
    return row


def _incident(db, project_id, incident_id):
    row = db.scalar(
        select(Incident).where(Incident.id == incident_id, Incident.project_id == project_id)
    )
    if row is None:
        raise ApiError(404, "not_found", "Incident not found.")
    return row


def _audit(db, project_id, principal, action, target_type, target_id):
    project = db.get(Project, project_id)
    record_audit(
        db,
        organization_id=project.organization_id,
        project_id=project_id,
        actor_user_id=principal.user.id if principal.kind == "session" else None,
        actor_key_id=principal.key.id if principal.kind == "key" else None,
        action=action,
        target_type=target_type,
        target_id=str(target_id),
    )


@router.get("/v1/alerts", response_model=list[RuleOut], operation_id="list_alert_rules")
def list_rules(
    project_id: uuid.UUID = Depends(require_project),
    _p=Depends(require("project:read")),
    db: Session = Depends(get_db),
):
    return [
        _rule_out(x)
        for x in db.scalars(
            select(AlertRule)
            .where(AlertRule.project_id == project_id)
            .order_by(AlertRule.created_at.desc(), AlertRule.id.desc())
            .limit(200)
        )
    ]


@router.post(
    "/v1/alerts", response_model=RuleOut, status_code=201, operation_id="create_alert_rule"
)
def create_rule(
    payload: RuleCreate,
    principal: Principal = Depends(require("alerts:manage")),
    db: Session = Depends(get_db),
):
    payload.checked()
    if principal.user is None:
        raise ApiError(401, "unauthorized", "An account session is required.")
    item = AlertRule(
        project_id=principal.project_id, created_by=principal.user.id, **payload.model_dump()
    )
    db.add(item)
    db.flush()
    _audit(db, principal.project_id, principal, "alert_rule.created", "alert_rule", item.id)
    db.commit()
    return _rule_out(item)


@router.get("/v1/alerts/{rule_id}", response_model=RuleOut, operation_id="get_alert_rule")
def get_rule(
    rule_id: uuid.UUID,
    project_id: uuid.UUID = Depends(require_project),
    _p=Depends(require("project:read")),
    db: Session = Depends(get_db),
):
    return _rule_out(_rule(db, project_id, rule_id))


@router.patch("/v1/alerts/{rule_id}", response_model=RuleOut, operation_id="update_alert_rule")
def patch_rule(
    rule_id: uuid.UUID,
    payload: RulePatch,
    principal: Principal = Depends(require("alerts:manage")),
    db: Session = Depends(get_db),
):
    item = _rule(db, principal.project_id, rule_id)
    values = payload.model_dump(exclude_unset=True)
    if values.get("metric", item.metric) not in METRICS or values.get(
        "comparator", item.comparator
    ) not in {"gt", "lt"}:
        raise ApiError(422, "invalid_alert_rule", "Metric or comparator is not supported.")
    for key, value in values.items():
        setattr(item, key, value)
    item.updated_at = datetime.now(UTC)
    _audit(db, principal.project_id, principal, "alert_rule.updated", "alert_rule", item.id)
    db.commit()
    return _rule_out(item)


@router.delete("/v1/alerts/{rule_id}", operation_id="delete_alert_rule")
def delete_rule(
    rule_id: uuid.UUID,
    principal: Principal = Depends(require("alerts:manage")),
    db: Session = Depends(get_db),
):
    item = _rule(db, principal.project_id, rule_id)
    _audit(db, principal.project_id, principal, "alert_rule.deleted", "alert_rule", item.id)
    db.delete(item)
    db.commit()
    return {"ok": True}


@router.post("/v1/alerts/{rule_id}/mute", response_model=RuleOut, operation_id="mute_alert_rule")
def mute_rule(
    rule_id: uuid.UUID,
    payload: MuteIn,
    principal: Principal = Depends(require("alerts:manage")),
    db: Session = Depends(get_db),
):
    if payload.until <= datetime.now(UTC):
        raise ApiError(422, "invalid_mute", "Mute expiry must be in the future.")
    item = _rule(db, principal.project_id, rule_id)
    item.muted_until = payload.until.astimezone(UTC)
    item.updated_at = datetime.now(UTC)
    _audit(db, principal.project_id, principal, "alert_rule.muted", "alert_rule", item.id)
    db.commit()
    return _rule_out(item)


@router.post(
    "/v1/alerts/{rule_id}/unmute", response_model=RuleOut, operation_id="unmute_alert_rule"
)
def unmute_rule(
    rule_id: uuid.UUID,
    principal: Principal = Depends(require("alerts:manage")),
    db: Session = Depends(get_db),
):
    item = _rule(db, principal.project_id, rule_id)
    item.muted_until = None
    item.updated_at = datetime.now(UTC)
    _audit(db, principal.project_id, principal, "alert_rule.unmuted", "alert_rule", item.id)
    db.commit()
    return _rule_out(item)


@router.get(
    "/v1/alerts/{rule_id}/evaluations",
    response_model=EvaluationPage,
    operation_id="list_alert_evaluations",
)
def evaluations(
    rule_id: uuid.UUID,
    cursor: uuid.UUID | None = None,
    limit: int = Query(50, ge=1, le=100),
    project_id: uuid.UUID = Depends(require_project),
    _p=Depends(require("project:read")),
    db: Session = Depends(get_db),
):
    _rule(db, project_id, rule_id)
    q = select(AlertEvaluation).where(
        AlertEvaluation.project_id == project_id, AlertEvaluation.rule_id == rule_id
    )
    if cursor:
        anchor = db.scalar(
            select(AlertEvaluation).where(
                AlertEvaluation.id == cursor,
                AlertEvaluation.project_id == project_id,
                AlertEvaluation.rule_id == rule_id,
            )
        )
        if anchor is None:
            raise ApiError(400, "invalid_cursor", "Evaluation cursor is invalid.")
        q = q.where(
            (AlertEvaluation.evaluated_at < anchor.evaluated_at)
            | (
                (AlertEvaluation.evaluated_at == anchor.evaluated_at)
                & (AlertEvaluation.id < cursor)
            )
        )
    rows = db.scalars(
        q.order_by(AlertEvaluation.evaluated_at.desc(), AlertEvaluation.id.desc()).limit(limit + 1)
    ).all()
    more = len(rows) > limit
    rows = rows[:limit]
    return {
        "items": [_evaluation_out(x) for x in rows],
        "next_cursor": str(rows[-1].id) if more and rows else None,
    }


@router.get("/v1/incidents", response_model=IncidentPage, operation_id="list_incidents")
def incidents(
    status: str | None = Query(None, pattern="^(open|acknowledged|resolved)$"),
    cursor: uuid.UUID | None = None,
    limit: int = Query(50, ge=1, le=100),
    project_id: uuid.UUID = Depends(require_project),
    _p=Depends(require("project:read")),
    db: Session = Depends(get_db),
):
    q = select(Incident).where(Incident.project_id == project_id)
    if status:
        q = q.where(Incident.status == status)
    if cursor:
        anchor = db.scalar(
            select(Incident).where(Incident.id == cursor, Incident.project_id == project_id)
        )
        if anchor is None:
            raise ApiError(400, "invalid_cursor", "Incident cursor is invalid.")
        q = q.where(
            (Incident.opened_at < anchor.opened_at)
            | ((Incident.opened_at == anchor.opened_at) & (Incident.id < cursor))
        )
    rows = db.scalars(
        q.order_by(Incident.opened_at.desc(), Incident.id.desc()).limit(limit + 1)
    ).all()
    more = len(rows) > limit
    rows = rows[:limit]
    return {
        "items": [_incident_out(db, x) for x in rows],
        "next_cursor": str(rows[-1].id) if more and rows else None,
    }


@router.get(
    "/v1/incidents/{incident_id}", response_model=IncidentDetailOut, operation_id="get_incident"
)
def get_incident(
    incident_id: uuid.UUID,
    project_id: uuid.UUID = Depends(require_project),
    _p=Depends(require("project:read")),
    db: Session = Depends(get_db),
):
    item = _incident(db, project_id, incident_id)
    timeline = db.scalars(
        select(AlertEvaluation)
        .where(
            AlertEvaluation.project_id == project_id,
            AlertEvaluation.rule_id == item.rule_id,
            AlertEvaluation.evaluated_at >= item.opened_at,
            AlertEvaluation.evaluated_at <= (item.resolved_at or datetime.max.replace(tzinfo=UTC)),
        )
        .order_by(AlertEvaluation.evaluated_at)
        .limit(500)
    ).all()
    return _incident_out(db, item) | {"evaluations": [_evaluation_out(x) for x in timeline]}


@router.post(
    "/v1/incidents/{incident_id}/acknowledge",
    response_model=IncidentOut,
    operation_id="acknowledge_incident",
)
def acknowledge(
    incident_id: uuid.UUID,
    principal: Principal = Depends(require("alerts:manage")),
    db: Session = Depends(get_db),
):
    item = _incident(db, principal.project_id, incident_id)
    if item.status == "resolved":
        raise ApiError(409, "incident_resolved", "A resolved incident cannot be acknowledged.")
    if item.status != "acknowledged":
        item.status = "acknowledged"
        item.acknowledged_at = datetime.now(UTC)
        if principal.user is None:
            raise ApiError(401, "unauthorized", "An account session is required.")
        item.acknowledged_by = principal.user.id
    _audit(db, principal.project_id, principal, "incident.acknowledged", "incident", item.id)
    db.commit()
    return _incident_out(db, item)


@router.post(
    "/v1/incidents/{incident_id}/resolve",
    response_model=IncidentOut,
    operation_id="resolve_incident",
)
def resolve(
    incident_id: uuid.UUID,
    principal: Principal = Depends(require("alerts:manage")),
    db: Session = Depends(get_db),
):
    item = _incident(db, principal.project_id, incident_id)
    if item.status != "resolved":
        item.status = "resolved"
        item.resolved_at = datetime.now(UTC)
        item.resolved_reason = "manual"
        rule = db.get(AlertRule, item.rule_id)
        item.last_notified_at = item.resolved_at
        db.add(
            Notification(
                project_id=item.project_id,
                incident_id=item.id,
                kind="app",
                event="resolved",
                created_at=item.resolved_at,
                delivery_state="delivered",
            )
        )
        if rule and rule.notify_webhook:
            db.add(
                Notification(
                    project_id=item.project_id,
                    incident_id=item.id,
                    kind="webhook",
                    event="resolved",
                    created_at=item.resolved_at,
                    delivery_state="pending",
                    next_attempt_at=item.resolved_at,
                )
            )
        _audit(db, principal.project_id, principal, "incident.resolved", "incident", item.id)
    db.commit()
    return _incident_out(db, item)


@router.get("/v1/notifications", response_model=NotificationPage, operation_id="list_notifications")
def notifications(
    project_id: uuid.UUID = Depends(require_project),
    limit: int = Query(50, ge=1, le=100),
    cursor: uuid.UUID | None = None,
    _p=Depends(require("project:read")),
    db: Session = Depends(get_db),
):
    q = select(Notification).where(
        Notification.project_id == project_id, Notification.kind == "app"
    )
    if cursor:
        anchor = db.scalar(
            select(Notification).where(
                Notification.id == cursor,
                Notification.project_id == project_id,
                Notification.kind == "app",
            )
        )
        if anchor is None:
            raise ApiError(400, "invalid_cursor", "Notification cursor is invalid.")
        q = q.where(
            (Notification.created_at < anchor.created_at)
            | ((Notification.created_at == anchor.created_at) & (Notification.id < cursor))
        )
    rows = db.scalars(
        q.order_by(Notification.created_at.desc(), Notification.id.desc()).limit(limit + 1)
    ).all()
    more = len(rows) > limit
    rows = rows[:limit]
    count = (
        db.scalar(
            select(func.count())
            .select_from(Notification)
            .where(
                Notification.project_id == project_id,
                Notification.kind == "app",
                Notification.read_at.is_(None),
            )
        )
        or 0
    )
    return {
        "items": [
            {
                "id": str(x.id),
                "incident_id": str(x.incident_id),
                "event": x.event,
                "created_at": x.created_at,
                "read_at": x.read_at,
            }
            for x in rows
        ],
        "unread_count": count,
        "next_cursor": str(rows[-1].id) if more and rows else None,
    }


@router.post("/v1/notifications/{notification_id}/read", operation_id="mark_notification_read")
def mark_read(
    notification_id: uuid.UUID,
    project_id: uuid.UUID = Depends(require_project),
    _p=Depends(require("project:read")),
    db: Session = Depends(get_db),
):
    item = db.scalar(
        select(Notification).where(
            Notification.id == notification_id,
            Notification.project_id == project_id,
            Notification.kind == "app",
        )
    )
    if item is None:
        raise ApiError(404, "not_found", "Notification not found.")
    item.read_at = item.read_at or datetime.now(UTC)
    db.commit()
    return {"ok": True}
