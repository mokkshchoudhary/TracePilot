# ruff: noqa: B008
"""Project isolated evaluation runs and human review."""

import hashlib
import json
import time
import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import Integer, case, func, select
from sqlalchemy.orm import Session

from tracepilot_api.config import get_settings
from tracepilot_api.db import get_db
from tracepilot_api.errors import ApiError
from tracepilot_api.jobs import dispatch_item, recover_stalled
from tracepilot_api.models import (
    EvaluationRun,
    HumanLabel,
    Membership,
    Project,
    RunItem,
    RunResult,
    SnapshotCase,
)
from tracepilot_api.security import Principal, require, require_dataset_read
from tracepilot_eval.evaluators import get as get_evaluator
from tracepilot_eval.judge import RUBRICS, cohens_kappa, percent_agreement

router = APIRouter(prefix="/v1/runs", tags=["runs"])
label_router = APIRouter(prefix="/v1", tags=["runs"])
_recovered: dict[uuid.UUID, float] = {}


class Spec(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str
    version: str = "1"
    config: dict = Field(default_factory=dict)
    threshold: float | None = Field(default=None, ge=0, le=1)


class RunCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    snapshot_id: uuid.UUID
    name: str = Field(min_length=1, max_length=128)
    provider: str = "mock"
    model: str = Field(min_length=1, max_length=128)
    params: dict = Field(default_factory=dict)
    prompt_text: str = Field(min_length=1, max_length=20000)
    evaluators: list[Spec] = Field(min_length=1, max_length=32)
    judge_rubrics: list[Spec] = Field(default_factory=list, max_length=8)
    seed: int = 20261222


class LabelCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    run_result_id: uuid.UUID
    score: int | None = Field(default=None, ge=1, le=5)
    passed: bool | None = None
    note: str | None = Field(default=None, max_length=500)

    @model_validator(mode="after")
    def exactly_one_value(self):
        if (self.score is None) == (self.passed is None):
            raise ValueError("Supply either score or passed.")
        return self


def _run(db, project_id, run_id):
    row = db.scalar(
        select(EvaluationRun).where(
            EvaluationRun.id == run_id, EvaluationRun.project_id == project_id
        )
    )
    if row is None:
        raise ApiError(404, "not_found", "Run not found.")
    return row


def _viewer(principal: Principal, db: Session) -> bool:
    if principal.kind == "key":
        return False
    if principal.project_id is None:
        return False
    if principal.user is None:
        return False
    project = db.get(Project, principal.project_id)
    membership = (
        db.get(Membership, (project.organization_id, principal.user.id)) if project else None
    )
    return membership is not None and membership.role == "viewer"


def _item_out(item, results, include_private):
    value = {
        "id": str(item.id),
        "position": item.position,
        "external_id": item.external_id,
        "status": item.status,
        "attempts": item.attempts,
        "latency_ms": item.latency_ms,
        "input_tokens": item.input_tokens,
        "output_tokens": item.output_tokens,
        "error_type": item.error_type,
        "skip_reason": item.skip_reason,
        "results": [
            {
                "kind": r.kind,
                "name": r.name,
                "version": r.version,
                "score": float(r.score) if r.score is not None else None,
                "passed": r.passed,
                "skipped": r.skipped,
                "skip_reason": r.skip_reason,
                "explanation": r.explanation,
                "simulated": r.simulated,
                "judge_error": r.judge_error,
            }
            for r in results
        ],
    }
    if include_private:
        value["content"] = item.content
        value["output"] = item.output
    return value


@router.post("", status_code=202, operation_id="create_evaluation_run")
def create_run(
    body: RunCreate,
    principal: Principal = Depends(require("evaluations:run")),
    db: Session = Depends(get_db),
):
    from tracepilot_api.models import DatasetSnapshot

    snapshot = db.scalar(
        select(DatasetSnapshot).where(
            DatasetSnapshot.id == body.snapshot_id,
            DatasetSnapshot.project_id == principal.project_id,
        )
    )
    if snapshot is None:
        raise ApiError(404, "not_found", "Dataset snapshot not found.")
    specs = []
    for spec in body.evaluators:
        try:
            evaluator = get_evaluator(spec.name, spec.version)
        except KeyError:
            raise ApiError(
                422, "invalid_evaluator", "Evaluator name or version is unavailable."
            ) from None
        import jsonschema

        try:
            jsonschema.validate(spec.config, evaluator.config_schema)
        except jsonschema.ValidationError:
            raise ApiError(
                422, "invalid_evaluator_config", "Evaluator configuration is invalid."
            ) from None
        specs.append(spec.model_dump())
    for spec in body.judge_rubrics:
        if spec.name not in RUBRICS or RUBRICS[spec.name].version != spec.version:
            raise ApiError(422, "invalid_rubric", "Judge rubric name or version is unavailable.")
    if body.provider != "mock" and not (
        body.provider == "ollama" and get_settings().enable_live_providers
    ):
        raise ApiError(422, "provider_unavailable", "Only the offline mock provider is enabled.")
    config = {
        "provider": body.provider,
        "model": body.model,
        "params": body.params,
        "prompt_text": body.prompt_text,
        "evaluators": specs,
        "judge_rubrics": [x.model_dump() for x in body.judge_rubrics],
        "seed": body.seed,
    }
    digest = hashlib.sha256(
        json.dumps(config, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    run = EvaluationRun(
        project_id=principal.project_id,
        snapshot_id=snapshot.id,
        name=body.name,
        config=config,
        config_digest=digest,
        status="queued",
        total_cases=snapshot.case_count,
        created_by=principal.user.id if principal.user else None,
    )
    db.add(run)
    db.flush()
    cases = db.scalars(
        select(SnapshotCase)
        .where(
            SnapshotCase.snapshot_id == snapshot.id, SnapshotCase.project_id == principal.project_id
        )
        .order_by(SnapshotCase.position)
    ).all()
    items = [
        RunItem(
            project_id=principal.project_id,
            run_id=run.id,
            position=c.position,
            external_id=c.external_id,
            content=c.content,
            status="queued",
        )
        for c in cases
    ]
    db.add_all(items)
    db.commit()
    for item in items:
        dispatch_item(item.id)
    return {"id": str(run.id), "status": "queued", "total_cases": len(items)}


@router.get("", operation_id="list_evaluation_runs")
def list_runs(
    cursor: int = Query(0, ge=0),
    status: str | None = None,
    limit: int = Query(20, ge=1, le=100),
    principal: Principal = Depends(require_dataset_read),
    db: Session = Depends(get_db),
):
    query = select(EvaluationRun).where(EvaluationRun.project_id == principal.project_id)
    if status:
        if status not in {"queued", "running", "succeeded", "failed", "cancelled"}:
            raise ApiError(422, "invalid_status", "Status filter is invalid.")
        query = query.where(EvaluationRun.status == status)
    rows = db.scalars(
        query.order_by(EvaluationRun.created_at.desc(), EvaluationRun.id.desc())
        .offset(cursor)
        .limit(limit + 1)
    ).all()
    more = len(rows) > limit
    rows = rows[:limit]
    return {
        "items": [_run_summary(row) for row in rows],
        "next_cursor": cursor + limit if more else None,
    }


def _run_summary(run):
    return {
        "id": str(run.id),
        "snapshot_id": str(run.snapshot_id),
        "name": run.name,
        "status": run.status,
        "total_cases": run.total_cases,
        "succeeded": run.succeeded,
        "failed": run.failed,
        "cancelled": run.cancelled,
        "skipped": run.skipped,
        "created_at": run.created_at.isoformat(),
        "started_at": run.started_at.isoformat() if run.started_at else None,
        "finished_at": run.finished_at.isoformat() if run.finished_at else None,
    }


@router.get("/{run_id}", operation_id="get_evaluation_run")
def get_run(
    run_id: uuid.UUID,
    principal: Principal = Depends(require_dataset_read),
    db: Session = Depends(get_db),
):
    run = _run(db, principal.project_id, run_id)
    if (
        run.status not in {"succeeded", "failed", "cancelled"}
        and time.monotonic() - _recovered.get(run.id, 0) >= 30
    ):
        _recovered[run.id] = time.monotonic()
        recover_stalled()
        db.expire(run)
    results = db.execute(
        select(
            RunResult.name,
            RunResult.kind,
            func.avg(RunResult.score),
            func.avg(
                case(
                    (RunResult.passed.is_(True), 1.0),
                    (RunResult.passed.is_(False), 0.0),
                    else_=None,
                )
            ),
            func.count(RunResult.score),
            func.sum(RunResult.skipped.cast(Integer)),
            func.sum(RunResult.judge_error.is_not(None).cast(Integer)),
        )
        .join(RunItem)
        .where(RunItem.run_id == run.id)
        .group_by(RunResult.kind, RunResult.name)
    ).all()
    latency = db.execute(
        select(
            func.percentile_cont(0.5).within_group(RunItem.latency_ms),
            func.percentile_cont(0.95).within_group(RunItem.latency_ms),
            func.sum(RunItem.input_tokens),
            func.sum(RunItem.output_tokens),
        ).where(RunItem.run_id == run.id, RunItem.status == "succeeded")
    ).one()
    return {
        **_run_summary(run),
        "aggregates": [
            {
                "kind": r[1],
                "name": r[0],
                "mean": float(r[2]) if r[2] is not None else None,
                "pass_rate": float(r[3]) if r[3] is not None else None,
                "scored": r[4],
                "skipped": r[5] or 0,
                "judge_errors": r[6] or 0,
            }
            for r in results
        ],
        "latency_ms": {
            "p50": float(latency[0]) if latency[0] is not None else None,
            "p95": float(latency[1]) if latency[1] is not None else None,
        },
        "tokens": {"input": latency[2] or 0, "output": latency[3] or 0},
    }


@router.get("/{run_id}/items", operation_id="list_run_items")
def list_items(
    run_id: uuid.UUID,
    cursor: int = Query(0, ge=0),
    status: str | None = None,
    passed: bool | None = None,
    evaluator: str | None = None,
    limit: int = Query(50, ge=1, le=100),
    principal: Principal = Depends(require_dataset_read),
    db: Session = Depends(get_db),
):
    run = _run(db, principal.project_id, run_id)
    query = select(RunItem).where(
        RunItem.run_id == run.id, RunItem.project_id == principal.project_id
    )
    if status:
        query = query.where(RunItem.status == status)
    if evaluator:
        query = query.where(
            RunItem.id.in_(select(RunResult.run_item_id).where(RunResult.name == evaluator))
        )
    if passed is not None:
        query = query.where(
            RunItem.id.in_(
                select(RunResult.run_item_id).where(
                    RunResult.passed == passed,
                    *([RunResult.name == evaluator] if evaluator else []),
                )
            )
        )
    rows = db.scalars(query.order_by(RunItem.position).offset(cursor).limit(limit + 1)).all()
    more = len(rows) > limit
    rows = rows[:limit]
    include_private = not _viewer(principal, db)
    return {
        "items": [
            _item_out(
                item,
                db.scalars(select(RunResult).where(RunResult.run_item_id == item.id)).all(),
                include_private,
            )
            for item in rows
        ],
        "next_cursor": cursor + limit if more else None,
    }


@router.get("/{run_id}/items/{item_id}", operation_id="get_run_item")
def get_item(
    run_id: uuid.UUID,
    item_id: uuid.UUID,
    principal: Principal = Depends(require_dataset_read),
    db: Session = Depends(get_db),
):
    _run(db, principal.project_id, run_id)
    item = db.scalar(
        select(RunItem).where(
            RunItem.id == item_id,
            RunItem.run_id == run_id,
            RunItem.project_id == principal.project_id,
        )
    )
    if item is None:
        raise ApiError(404, "not_found", "Run item not found.")
    results = db.scalars(select(RunResult).where(RunResult.run_item_id == item.id)).all()
    return {
        **_item_out(item, results, not _viewer(principal, db)),
        "attempt_history": item.attempts,
    }


@router.post("/{run_id}/cancel", operation_id="cancel_evaluation_run")
def cancel_run(
    run_id: uuid.UUID,
    principal: Principal = Depends(require("evaluations:run")),
    db: Session = Depends(get_db),
):
    run = _run(db, principal.project_id, run_id)
    if run.status in {"succeeded", "failed", "cancelled"}:
        return _run_summary(run)
    run.cancel_requested_at = datetime.now(UTC)
    db.query(RunItem).filter(RunItem.run_id == run.id, RunItem.status == "queued").update(
        {"status": "cancelled", "finished_at": datetime.now(UTC)}, synchronize_session=False
    )
    db.flush()
    from tracepilot_api.jobs import _finish

    _finish(db, run)
    db.commit()
    return _run_summary(run)


@router.post("/{run_id}/retry-failed", status_code=202, operation_id="retry_failed_run_items")
def retry_failed(
    run_id: uuid.UUID,
    principal: Principal = Depends(require("evaluations:run")),
    db: Session = Depends(get_db),
):
    run = _run(db, principal.project_id, run_id)
    items = db.scalars(
        select(RunItem).where(RunItem.run_id == run.id, RunItem.status == "failed")
    ).all()
    for item in items:
        (
            item.status,
            item.attempts,
            item.error_type,
            item.error_category,
            item.finished_at,
            item.dispatched_at,
        ) = "queued", 0, None, None, None, None
    run.status, run.finished_at, run.cancel_requested_at = "queued", None, None
    db.commit()
    for item in items:
        dispatch_item(item.id)
    return {"run_id": str(run.id), "queued": len(items)}


@router.get("/{run_id}/events", operation_id="stream_run_events")
def events(
    run_id: uuid.UUID,
    request: Request,
    principal: Principal = Depends(require_dataset_read),
    db: Session = Depends(get_db),
):
    _run(db, principal.project_id, run_id)
    last_id = request.headers.get("Last-Event-ID", "0")
    try:
        sequence = int(last_id)
    except ValueError:
        sequence = 0

    def stream():
        nonlocal sequence
        previous = None
        while True:
            db.expire_all()
            current = _run(db, principal.project_id, run_id)
            snapshot = {**_run_summary(current)}
            encoded = json.dumps(snapshot, separators=(",", ":"))
            if encoded != previous:
                sequence += 1
                previous = encoded
                yield f"id: {sequence}\nevent: progress\ndata: {encoded}\n\n"
            if snapshot["status"] in {"succeeded", "failed", "cancelled"}:
                sequence += 1
                yield f"id: {sequence}\nevent: done\ndata: {encoded}\n\n"
                return
            time.sleep(1)

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.get("/{run_id}/review-queue", operation_id="list_review_queue")
def review_queue(
    run_id: uuid.UUID,
    principal: Principal = Depends(require("datasets:manage")),
    db: Session = Depends(get_db),
):
    run = _run(db, principal.project_id, run_id)
    if not principal.user:
        raise ApiError(403, "forbidden", "Human review requires an account session.")
    rows = db.execute(
        select(RunResult, RunItem)
        .join(RunItem)
        .outerjoin(
            HumanLabel,
            (HumanLabel.run_result_id == RunResult.id)
            & (HumanLabel.reviewer_user_id == principal.user.id),
        )
        .where(RunItem.run_id == run.id, RunResult.kind == "judge", HumanLabel.id.is_(None))
    ).all()
    return {
        "items": [
            {
                "run_result_id": str(r.id),
                "item_id": str(i.id),
                "external_id": i.external_id,
                "content": i.content,
                "output": i.output,
                "rubric": r.name,
                "version": r.version,
                "score": float(r.score) if r.score is not None else None,
                "simulated": r.simulated,
            }
            for r, i in rows
        ]
    }


@label_router.post("/review-labels", operation_id="create_review_label")
def create_label(
    body: LabelCreate,
    principal: Principal = Depends(require("datasets:manage")),
    db: Session = Depends(get_db),
):
    if not principal.user:
        raise ApiError(403, "forbidden", "Human review requires an account session.")
    if (body.score is None) == (body.passed is None):
        raise ApiError(422, "invalid_label", "Supply either score or passed.")
    result = db.scalar(
        select(RunResult).where(
            RunResult.id == body.run_result_id,
            RunResult.project_id == principal.project_id,
            RunResult.kind == "judge",
        )
    )
    if result is None:
        raise ApiError(404, "not_found", "Judge result not found.")
    label = HumanLabel(
        project_id=principal.project_id,
        run_result_id=result.id,
        reviewer_user_id=principal.user.id,
        score=body.score,
        passed=body.passed,
        note=body.note,
    )
    db.add(label)
    try:
        db.commit()
    except Exception:
        db.rollback()
        raise ApiError(409, "label_exists", "A label from this reviewer already exists.") from None
    return {"id": str(label.id), "created_at": label.created_at.isoformat()}


@router.get("/{run_id}/agreement", operation_id="get_run_agreement")
def agreement(
    run_id: uuid.UUID,
    principal: Principal = Depends(require_dataset_read),
    db: Session = Depends(get_db),
):
    run = _run(db, principal.project_id, run_id)
    output = []
    names = db.scalars(
        select(RunResult.name)
        .join(RunItem)
        .where(RunItem.run_id == run.id, RunResult.kind == "judge")
        .distinct()
    ).all()
    for name in names:
        rows = db.execute(
            select(HumanLabel.run_result_id, HumanLabel.score, HumanLabel.passed)
            .join(RunResult)
            .join(RunItem)
            .where(
                RunItem.run_id == run.id,
                RunResult.name == name,
                HumanLabel.project_id == principal.project_id,
            )
            .order_by(HumanLabel.run_result_id, HumanLabel.reviewer_user_id)
        ).all()
        by_item: dict[uuid.UUID, list[float | bool | None]] = {}
        for item_id, score, passed_value in rows:
            by_item.setdefault(item_id, []).append(score if score is not None else passed_value)
        pairs = [(vals[0], vals[1]) for vals in by_item.values() if len(vals) >= 2]
        percent, kappa = (
            percent_agreement([p[0] for p in pairs], [p[1] for p in pairs]),
            cohens_kappa([p[0] for p in pairs], [p[1] for p in pairs]),
        )
        output.append(
            {
                "rubric": name,
                "paired_count": len(pairs),
                "percent_agreement": percent.value,
                "cohens_kappa": kappa.value,
                "reason": "no human labels yet"
                if not rows
                else (kappa.reason if kappa.value is None else None),
            }
        )
    return {"items": output}
