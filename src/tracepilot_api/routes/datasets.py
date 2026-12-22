# ruff: noqa: B008
"""Project scoped datasets, case import/export and immutable snapshots."""

import hashlib
import json
import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import any_, func, select, tuple_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from tracepilot_api.db import get_db
from tracepilot_api.errors import ApiError
from tracepilot_api.models import (
    Dataset,
    DatasetCase,
    DatasetSnapshot,
    Project,
    SnapshotCase,
    Span,
    Trace,
)
from tracepilot_api.routes.traces import _cursor_decode, _cursor_encode, _filters
from tracepilot_api.security import (
    Principal,
    require,
    require_dataset_project,
    require_dataset_read,
)
from tracepilot_api.services.identity import record_audit
from tracepilot_eval.cases import EvaluationCase, export_jsonl, import_jsonl, validate_case
from tracepilot_eval.evaluators import list as list_evaluators
from tracepilot_eval.judge import RUBRICS

router = APIRouter(prefix="/v1", tags=["datasets"])


def _principal_project(principal: Principal) -> uuid.UUID:
    if principal.project_id is None:
        raise ApiError(404, "not_found", "Project not found.")
    return principal.project_id


class InputModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class DatasetCreate(InputModel):
    name: str = Field(pattern=r"^[a-z0-9][a-z0-9_.-]{0,63}$")
    description: str | None = Field(default=None, max_length=512)


class DatasetPatch(InputModel):
    name: str | None = Field(default=None, pattern=r"^[a-z0-9][a-z0-9_.-]{0,63}$")
    description: str | None = Field(default=None, max_length=512)
    archived: bool | None = None


class SnapshotCreate(InputModel):
    note: str | None = Field(default=None, max_length=256)


def _project(db: Session, project_id: uuid.UUID) -> Project:
    project = db.get(Project, project_id)
    if project is None:
        raise ApiError(404, "not_found", "Project not found.")
    return project


def _dataset(
    db: Session, project_id: uuid.UUID, dataset_id: uuid.UUID, *, lock: bool = False
) -> Dataset:
    query = select(Dataset).where(Dataset.id == dataset_id, Dataset.project_id == project_id)
    if lock:
        query = query.with_for_update()
    row = db.scalar(query)
    if row is None:
        raise ApiError(404, "not_found", "Dataset not found.")
    return row


def _snapshot(db: Session, project_id: uuid.UUID, snapshot_id: uuid.UUID) -> DatasetSnapshot:
    row = db.scalar(
        select(DatasetSnapshot).where(
            DatasetSnapshot.id == snapshot_id, DatasetSnapshot.project_id == project_id
        )
    )
    if row is None:
        raise ApiError(404, "not_found", "Dataset snapshot not found.")
    return row


def _cursor_uuid(decoded: tuple[datetime, str]) -> uuid.UUID:
    try:
        return uuid.UUID(decoded[1])
    except (ValueError, AttributeError):
        raise ApiError(400, "invalid_cursor", "Cursor is invalid for these filters.") from None


def _audit(
    db: Session,
    project: Project,
    principal: Principal,
    action: str,
    target_type: str,
    target_id: str,
    metadata=None,
):
    record_audit(
        db,
        organization_id=project.organization_id,
        project_id=project.id,
        actor_user_id=principal.user.id if principal.user else None,
        actor_key_id=principal.key.id if principal.key else None,
        action=action,
        target_type=target_type,
        target_id=target_id,
        metadata=metadata or {},
    )


def _case_dict(case: DatasetCase) -> dict:
    return {
        "external_id": case.external_id,
        "task": case.task,
        "input": case.input,
        "reference_answer": case.reference_answer,
        "expected_tools": case.expected_tools,
        "documents": case.documents,
        "tags": case.tags or [],
        "source_trace_id": case.source_trace_id,
        "expected_label": case.expected_label,
        "metadata": case.metadata_json or {},
    }


def _case_out(case: DatasetCase) -> dict:
    return {
        "id": str(case.id),
        **_case_dict(case),
        "created_at": case.created_at,
        "updated_at": case.updated_at,
    }


def _new_case(
    db: Session, project_id: uuid.UUID, dataset_id: uuid.UUID, value: EvaluationCase
) -> DatasetCase:
    content = value.to_dict()
    if len(json.dumps(content, ensure_ascii=False, separators=(",", ":")).encode("utf-8")) > 65536:
        raise ApiError(422, "case_too_large", "Case exceeds the 64 KiB limit.")
    return DatasetCase(
        project_id=project_id,
        dataset_id=dataset_id,
        external_id=value.external_id,
        task=value.task,
        input=value.input,
        reference_answer=value.reference_answer,
        expected_tools=[{"name": t.name, "arguments": t.arguments} for t in value.expected_tools]
        if value.expected_tools is not None
        else None,
        documents=[{"id": d.id, "text": d.text} for d in value.documents]
        if value.documents is not None
        else None,
        tags=list(value.tags),
        source_trace_id=value.source_trace_id.lower() if value.source_trace_id else None,
        expected_label=value.expected_label,
        metadata_json=value.metadata,
    )


def _validated(raw: dict, source_trace_id: str | None = None) -> EvaluationCase:
    value = dict(raw)
    if source_trace_id is not None:
        value["source_trace_id"] = (
            source_trace_id.lower() if isinstance(source_trace_id, str) else source_trace_id
        )
        if "input" not in value:
            raise ApiError(
                422, "invalid_case", "A sanitised input object is required for trace-derived cases."
            )
    case, errors = validate_case(value)
    if errors or case is None:
        raise ApiError(422, "invalid_case", "Case validation failed: " + "; ".join(errors[:8]))
    return case


def _check_source(db: Session, project_id: uuid.UUID, source_trace_id: str | None):
    if source_trace_id and db.get(Trace, (project_id, source_trace_id.lower())) is None:
        raise ApiError(404, "not_found", "Source trace not found.")


def _create_snapshot(
    db: Session, dataset: Dataset, principal: Principal, note: str | None = None
) -> DatasetSnapshot:
    cases = db.scalars(
        select(DatasetCase)
        .where(DatasetCase.project_id == dataset.project_id, DatasetCase.dataset_id == dataset.id)
        .order_by(DatasetCase.external_id)
    ).all()
    contents = [_case_dict(case) for case in cases]
    canonical = json.dumps(
        contents, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode()
    version = (
        db.scalar(
            select(func.max(DatasetSnapshot.version)).where(
                DatasetSnapshot.dataset_id == dataset.id
            )
        )
        or 0
    ) + 1
    row = DatasetSnapshot(
        project_id=dataset.project_id,
        dataset_id=dataset.id,
        version=version,
        name=f"{dataset.name}@{version}",
        case_count=len(cases),
        content_digest=hashlib.sha256(canonical).hexdigest(),
        note=note,
        created_by=principal.user.id if principal.user else None,
    )
    db.add(row)
    db.flush()
    db.add_all(
        SnapshotCase(
            snapshot_id=row.id,
            project_id=dataset.project_id,
            position=index,
            external_id=case.external_id,
            content=content,
        )
        for index, (case, content) in enumerate(zip(cases, contents, strict=True))
    )
    return row


def _snapshot_out(row: DatasetSnapshot) -> dict:
    return {
        "id": str(row.id),
        "dataset_id": str(row.dataset_id),
        "version": row.version,
        "name": row.name,
        "case_count": row.case_count,
        "content_digest": row.content_digest,
        "note": row.note,
        "created_at": row.created_at,
    }


@router.get("/datasets", operation_id="list_datasets")
def list_datasets(
    limit: int = Query(20, ge=1, le=100),
    cursor: str | None = None,
    db: Session = Depends(get_db),
    project_id: uuid.UUID = Depends(require_dataset_project),
):
    fp = _filters({"archived": False})
    query = select(Dataset).where(Dataset.project_id == project_id, Dataset.archived_at.is_(None))
    decoded = _cursor_decode(cursor, fp)
    if decoded:
        query = query.where(
            tuple_(Dataset.updated_at, Dataset.id) < (decoded[0], _cursor_uuid(decoded))
        )
    rows = list(
        db.scalars(query.order_by(Dataset.updated_at.desc(), Dataset.id.desc()).limit(limit + 1))
    )
    more = len(rows) > limit
    rows = rows[:limit]
    items = []
    for row in rows:
        count = (
            db.scalar(
                select(func.count())
                .select_from(DatasetCase)
                .where(DatasetCase.dataset_id == row.id)
            )
            or 0
        )
        latest = db.scalar(
            select(DatasetSnapshot)
            .where(DatasetSnapshot.dataset_id == row.id)
            .order_by(DatasetSnapshot.version.desc())
            .limit(1)
        )
        items.append(
            {
                "id": str(row.id),
                "name": row.name,
                "description": row.description,
                "case_count": count,
                "latest_snapshot": _snapshot_out(latest) if latest else None,
                "created_at": row.created_at,
                "updated_at": row.updated_at,
                "archived_at": row.archived_at,
            }
        )
    next_cursor = (
        _cursor_encode(rows[-1].updated_at, str(rows[-1].id), fp) if more and rows else None
    )
    return {"items": items, "next_cursor": next_cursor}


@router.post("/datasets", status_code=201, operation_id="create_dataset")
def create_dataset(
    payload: DatasetCreate,
    principal: Principal = Depends(require("datasets:manage")),
    db: Session = Depends(get_db),
):
    project = _project(db, _principal_project(principal))
    row = Dataset(
        project_id=project.id,
        name=payload.name,
        description=payload.description,
        created_by=principal.user.id if principal.user else None,
    )
    db.add(row)
    _audit(db, project, principal, "dataset.created", "dataset", str(row.id))
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise ApiError(
            409, "dataset_name_exists", "A dataset with this name already exists."
        ) from None
    db.refresh(row)
    return {
        "id": str(row.id),
        "name": row.name,
        "description": row.description,
        "case_count": 0,
        "created_at": row.created_at,
        "updated_at": row.updated_at,
        "archived_at": None,
        "latest_snapshot": None,
    }


@router.get("/datasets/{dataset_id}", operation_id="get_dataset")
def get_dataset(
    dataset_id: uuid.UUID,
    db: Session = Depends(get_db),
    project_id: uuid.UUID = Depends(require_dataset_project),
):
    row = _dataset(db, project_id, dataset_id)
    count = (
        db.scalar(
            select(func.count()).select_from(DatasetCase).where(DatasetCase.dataset_id == row.id)
        )
        or 0
    )
    latest = db.scalar(
        select(DatasetSnapshot)
        .where(DatasetSnapshot.dataset_id == row.id)
        .order_by(DatasetSnapshot.version.desc())
        .limit(1)
    )
    return {
        "id": str(row.id),
        "name": row.name,
        "description": row.description,
        "case_count": count,
        "created_at": row.created_at,
        "updated_at": row.updated_at,
        "archived_at": row.archived_at,
        "latest_snapshot": _snapshot_out(latest) if latest else None,
    }


@router.patch("/datasets/{dataset_id}", operation_id="update_dataset")
def update_dataset(
    dataset_id: uuid.UUID,
    payload: DatasetPatch,
    principal: Principal = Depends(require("datasets:manage")),
    db: Session = Depends(get_db),
):
    project = _project(db, _principal_project(principal))
    row = _dataset(db, project.id, dataset_id)
    data = payload.model_dump(exclude_unset=True)
    if any(data[field] is None for field in ("name", "archived") if field in data):
        raise ApiError(422, "invalid_request", "name and archived must not be null.")
    if "archived" in data:
        if data.pop("archived"):
            row.archived_at = row.archived_at or datetime.now(UTC)
        else:
            row.archived_at = None
    for field, value in data.items():
        setattr(row, field, value)
    row.updated_at = datetime.now(UTC)
    action = "dataset.archived" if row.archived_at else "dataset.updated"
    _audit(db, project, principal, action, "dataset", str(row.id))
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise ApiError(
            409, "dataset_name_exists", "A dataset with this name already exists."
        ) from None
    db.refresh(row)
    return get_dataset(dataset_id, db, project.id)


@router.delete("/datasets/{dataset_id}", status_code=204, operation_id="archive_dataset")
def archive_dataset(
    dataset_id: uuid.UUID,
    principal: Principal = Depends(require("datasets:manage")),
    db: Session = Depends(get_db),
):
    project = _project(db, _principal_project(principal))
    row = _dataset(db, project.id, dataset_id)
    if row.archived_at is None:
        row.archived_at = datetime.now(UTC)
        row.updated_at = row.archived_at
        _audit(db, project, principal, "dataset.archived", "dataset", str(row.id))
    db.commit()
    return Response(status_code=204)


@router.get("/datasets/{dataset_id}/cases", operation_id="list_dataset_cases")
def list_cases(
    dataset_id: uuid.UUID,
    tag: str | None = Query(None, max_length=64),
    task: str | None = Query(None, max_length=64),
    label: str | None = Query(None, pattern="^(pass|fail)$"),
    q: str | None = Query(None, max_length=128),
    limit: int = Query(50, ge=1, le=100),
    cursor: str | None = None,
    db: Session = Depends(get_db),
    project_id: uuid.UUID = Depends(require_dataset_project),
):
    _dataset(db, project_id, dataset_id)
    f = {"dataset_id": str(dataset_id), "tag": tag, "task": task, "label": label, "q": q}
    fp = _filters(f)
    query = select(DatasetCase).where(
        DatasetCase.project_id == project_id, DatasetCase.dataset_id == dataset_id
    )
    if tag:
        query = query.where(any_(DatasetCase.tags) == tag)
    if task:
        query = query.where(DatasetCase.task == task)
    if label:
        query = query.where(DatasetCase.expected_label == label)
    if q:
        escaped = q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        query = query.where(DatasetCase.external_id.ilike(f"%{escaped}%", escape="\\"))
    decoded = _cursor_decode(cursor, fp)
    if decoded:
        query = query.where(
            tuple_(DatasetCase.created_at, DatasetCase.id) > (decoded[0], _cursor_uuid(decoded))
        )
    rows = list(db.scalars(query.order_by(DatasetCase.created_at, DatasetCase.id).limit(limit + 1)))
    more = len(rows) > limit
    rows = rows[:limit]
    return {
        "items": [_case_out(row) for row in rows],
        "next_cursor": _cursor_encode(rows[-1].created_at, str(rows[-1].id), fp)
        if more and rows
        else None,
    }


@router.post("/datasets/{dataset_id}/cases", status_code=201, operation_id="create_dataset_case")
def create_case(
    dataset_id: uuid.UUID,
    payload: dict,
    principal: Principal = Depends(require("datasets:manage")),
    db: Session = Depends(get_db),
):
    project = _project(db, _principal_project(principal))
    dataset = _dataset(db, project.id, dataset_id, lock=True)
    source_id = payload.get("source_trace_id")
    case = _validated(payload, source_id)
    _check_source(db, project.id, case.source_trace_id)
    count = (
        db.scalar(
            select(func.count())
            .select_from(DatasetCase)
            .where(DatasetCase.dataset_id == dataset.id)
        )
        or 0
    )
    if count >= 20_000:
        raise ApiError(422, "dataset_case_limit", "Dataset cannot contain more than 20,000 cases.")
    row = _new_case(db, project.id, dataset.id, case)
    db.add(row)
    dataset.updated_at = datetime.now(UTC)
    if case.source_trace_id:
        _audit(
            db,
            project,
            principal,
            "dataset.case_from_trace",
            "dataset_case",
            str(row.id),
            {"dataset_id": str(dataset.id), "source_trace_id": case.source_trace_id},
        )
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise ApiError(409, "case_exists", "A case with this external ID already exists.") from None
    db.refresh(row)
    return _case_out(row)


@router.get("/datasets/{dataset_id}/cases/{case_id}", operation_id="get_dataset_case")
def get_case(
    dataset_id: uuid.UUID,
    case_id: uuid.UUID,
    db: Session = Depends(get_db),
    project_id: uuid.UUID = Depends(require_dataset_project),
):
    _dataset(db, project_id, dataset_id)
    row = db.scalar(
        select(DatasetCase).where(
            DatasetCase.project_id == project_id,
            DatasetCase.dataset_id == dataset_id,
            DatasetCase.id == case_id,
        )
    )
    if row is None:
        raise ApiError(404, "not_found", "Dataset case not found.")
    return _case_out(row)


@router.put("/datasets/{dataset_id}/cases/{case_id}", operation_id="update_dataset_case")
def update_case(
    dataset_id: uuid.UUID,
    case_id: uuid.UUID,
    payload: dict,
    principal: Principal = Depends(require("datasets:manage")),
    db: Session = Depends(get_db),
):
    project = _project(db, _principal_project(principal))
    dataset = _dataset(db, project.id, dataset_id, lock=True)
    row = db.scalar(
        select(DatasetCase).where(
            DatasetCase.project_id == project.id,
            DatasetCase.dataset_id == dataset.id,
            DatasetCase.id == case_id,
        )
    )
    if row is None:
        raise ApiError(404, "not_found", "Dataset case not found.")
    case = _validated(payload, payload.get("source_trace_id"))
    _check_source(db, project.id, case.source_trace_id)
    replacement = _new_case(db, project.id, dataset.id, case)
    for field in (
        "external_id",
        "task",
        "input",
        "reference_answer",
        "expected_tools",
        "documents",
        "tags",
        "source_trace_id",
        "expected_label",
        "metadata_json",
    ):
        setattr(row, field, getattr(replacement, field))
    row.updated_at = dataset.updated_at = datetime.now(UTC)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise ApiError(409, "case_exists", "A case with this external ID already exists.") from None
    db.refresh(row)
    return _case_out(row)


@router.delete(
    "/datasets/{dataset_id}/cases/{case_id}", status_code=204, operation_id="delete_dataset_case"
)
def delete_case(
    dataset_id: uuid.UUID,
    case_id: uuid.UUID,
    principal: Principal = Depends(require("datasets:manage")),
    db: Session = Depends(get_db),
):
    dataset = _dataset(db, _principal_project(principal), dataset_id)
    row = db.scalar(
        select(DatasetCase).where(
            DatasetCase.project_id == _principal_project(principal),
            DatasetCase.dataset_id == dataset.id,
            DatasetCase.id == case_id,
        )
    )
    if row is None:
        raise ApiError(404, "not_found", "Dataset case not found.")
    db.delete(row)
    dataset.updated_at = datetime.now(UTC)
    db.commit()
    return Response(status_code=204)


@router.post("/datasets/{dataset_id}/import", operation_id="import_dataset_cases")
async def import_cases(
    dataset_id: uuid.UUID,
    request: Request,
    on_conflict: str = Query("error", pattern="^(skip|replace|error)$"),
    atomic: bool = Query(True),
    principal: Principal = Depends(require("datasets:manage")),
    db: Session = Depends(get_db),
):
    project = _project(db, _principal_project(principal))
    dataset = _dataset(db, project.id, dataset_id, lock=True)
    if (
        request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
        != "application/x-ndjson"
    ):
        raise ApiError(415, "unsupported_media_type", "Import requires application/x-ndjson.")
    data = await request.body()
    cases, errors = import_jsonl(data)
    if any(error.line == 0 for error in errors):
        raise ApiError(422, "invalid_import", "Import exceeds a supported format or row limit.")

    def row_code(message: str) -> str:
        if "duplicate external_id" in message:
            return "duplicate_external_id"
        if "exceeds" in message:
            return "limit_exceeded"
        if "UTF-8" in message:
            return "invalid_encoding"
        if "JSON" in message:
            return "invalid_json"
        return "invalid_case"

    row_errors = [
        {"line": error.line, "code": row_code(error.message), "message": error.message}
        for error in errors
    ]
    source_lines: dict[str, list[int]] = {}
    for line_number, line_text in enumerate(data.decode("utf-8", errors="replace").splitlines(), 1):
        try:
            external_id = json.loads(line_text).get("external_id")
        except (AttributeError, json.JSONDecodeError, RecursionError):
            continue
        if isinstance(external_id, str):
            source_lines.setdefault(external_id, []).append(line_number)
    existing: dict[str, DatasetCase | None] = {
        row.external_id: row
        for row in db.scalars(select(DatasetCase).where(DatasetCase.dataset_id == dataset.id))
    }
    imported = skipped = replaced = 0
    actions: list[tuple[str, EvaluationCase, DatasetCase | None]] = []
    for line, case in enumerate(cases, 1):
        row_line = source_lines.get(case.external_id, [line])[0]
        if (
            case.source_trace_id
            and db.get(Trace, (project.id, case.source_trace_id.lower())) is None
        ):
            row_errors.append(
                {
                    "line": row_line,
                    "code": "source_trace_not_found",
                    "message": "Source trace not found in this project.",
                }
            )
            continue
        current = existing.get(case.external_id)
        if current is None:
            actions.append(("insert", case, None))
            existing[case.external_id] = None
        elif on_conflict == "skip":
            skipped += 1
        elif on_conflict == "replace":
            actions.append(("replace", case, current))
            replaced += 1
        else:
            row_errors.append(
                {
                    "line": line,
                    "code": "duplicate_external_id",
                    "message": "external_id already exists in this dataset.",
                }
            )
    current_count = (
        db.scalar(
            select(func.count())
            .select_from(DatasetCase)
            .where(DatasetCase.dataset_id == dataset.id)
        )
        or 0
    )
    inserts = sum(action == "insert" for action, _, _ in actions)
    if current_count + inserts > 20_000:
        row_errors.append(
            {
                "line": 0,
                "code": "dataset_case_limit",
                "message": "Dataset cannot contain more than 20,000 cases.",
            }
        )
    if atomic and row_errors:
        return {"imported": 0, "skipped": 0, "replaced": 0, "row_errors": row_errors}
    try:
        for action, case, current in actions:
            if action == "insert":
                db.add(_new_case(db, project.id, dataset.id, case))
                imported += 1
            else:
                if current is None:
                    raise RuntimeError("Replacement case disappeared during import.")
                replacement = _new_case(db, project.id, dataset.id, case)
                for field in (
                    "external_id",
                    "task",
                    "input",
                    "reference_answer",
                    "expected_tools",
                    "documents",
                    "tags",
                    "source_trace_id",
                    "expected_label",
                    "metadata_json",
                ):
                    setattr(current, field, getattr(replacement, field))
                current.updated_at = datetime.now(UTC)
        if actions:
            dataset.updated_at = datetime.now(UTC)
        db.flush()
        _audit(
            db,
            project,
            principal,
            "dataset.imported",
            "dataset",
            str(dataset.id),
            {
                "imported": imported,
                "skipped": skipped,
                "replaced": replaced,
                "row_errors": len(row_errors),
            },
        )
        db.commit()
    except (IntegrityError, ApiError):
        db.rollback()
        raise ApiError(422, "import_failed", "Dataset import could not be committed.") from None
    return {
        "imported": imported,
        "skipped": skipped,
        "replaced": replaced,
        "row_errors": row_errors,
    }


def _jsonl_response(cases: list[dict]):
    parsed = []
    for value in cases:
        case, errors = validate_case(value)
        if errors or case is None:
            raise ApiError(500, "dataset_corrupt", "Stored dataset case failed validation.")
        parsed.append(case)
    return StreamingResponse(iter([export_jsonl(parsed)]), media_type="application/x-ndjson")


@router.get("/datasets/{dataset_id}/export", operation_id="export_dataset")
def export_dataset(
    dataset_id: uuid.UUID,
    db: Session = Depends(get_db),
    project_id: uuid.UUID = Depends(require_dataset_project),
):
    _dataset(db, project_id, dataset_id)
    cases = db.scalars(
        select(DatasetCase)
        .where(DatasetCase.dataset_id == dataset_id)
        .order_by(DatasetCase.external_id)
    ).all()
    return _jsonl_response([_case_dict(case) for case in cases])


@router.post(
    "/datasets/{dataset_id}/snapshots", status_code=201, operation_id="create_dataset_snapshot"
)
def create_snapshot(
    dataset_id: uuid.UUID,
    payload: SnapshotCreate,
    principal: Principal = Depends(require("datasets:manage")),
    db: Session = Depends(get_db),
):
    project = _project(db, _principal_project(principal))
    dataset = _dataset(db, project.id, dataset_id)
    row = _create_snapshot(db, dataset, principal, payload.note)
    _audit(
        db,
        project,
        principal,
        "dataset.snapshot_created",
        "dataset_snapshot",
        str(row.id),
        {
            "version": row.version,
            "case_count": row.case_count,
            "content_digest": row.content_digest,
        },
    )
    db.commit()
    db.refresh(row)
    return _snapshot_out(row)


@router.get("/datasets/{dataset_id}/snapshots", operation_id="list_dataset_snapshots")
def list_snapshots(
    dataset_id: uuid.UUID,
    limit: int = Query(50, ge=1, le=100),
    cursor: str | None = None,
    db: Session = Depends(get_db),
    project_id: uuid.UUID = Depends(require_dataset_project),
):
    _dataset(db, project_id, dataset_id)
    fp = _filters({"dataset_id": str(dataset_id)})
    query = select(DatasetSnapshot).where(
        DatasetSnapshot.project_id == project_id, DatasetSnapshot.dataset_id == dataset_id
    )
    decoded = _cursor_decode(cursor, fp)
    if decoded:
        query = query.where(
            tuple_(DatasetSnapshot.created_at, DatasetSnapshot.id)
            < (decoded[0], _cursor_uuid(decoded))
        )
    rows = list(
        db.scalars(
            query.order_by(DatasetSnapshot.created_at.desc(), DatasetSnapshot.id.desc()).limit(
                limit + 1
            )
        )
    )
    more = len(rows) > limit
    rows = rows[:limit]
    return {
        "items": [_snapshot_out(row) for row in rows],
        "next_cursor": _cursor_encode(rows[-1].created_at, str(rows[-1].id), fp)
        if more and rows
        else None,
    }


@router.get("/snapshots/{snapshot_id}", operation_id="get_dataset_snapshot")
def get_snapshot(
    snapshot_id: uuid.UUID,
    db: Session = Depends(get_db),
    project_id: uuid.UUID = Depends(require_dataset_project),
):
    return _snapshot_out(_snapshot(db, project_id, snapshot_id))


@router.get("/snapshots/{snapshot_id}/cases", operation_id="list_snapshot_cases")
def list_snapshot_cases(
    snapshot_id: uuid.UUID,
    limit: int = Query(50, ge=1, le=100),
    cursor: str | None = None,
    db: Session = Depends(get_db),
    project_id: uuid.UUID = Depends(require_dataset_project),
):
    _snapshot(db, project_id, snapshot_id)
    fingerprint = _filters({"snapshot_id": str(snapshot_id)})
    decoded = _cursor_decode(cursor, fingerprint)
    start = int(decoded[0].timestamp()) if decoded else 0
    if start < 0:
        raise ApiError(400, "invalid_cursor", "Snapshot cursor is invalid.")
    rows = db.scalars(
        select(SnapshotCase)
        .where(SnapshotCase.snapshot_id == snapshot_id, SnapshotCase.project_id == project_id)
        .order_by(SnapshotCase.position)
        .offset(start)
        .limit(limit + 1)
    ).all()
    more = len(rows) > limit
    rows = rows[:limit]
    return {
        "items": [{"position": row.position, **row.content} for row in rows],
        "next_cursor": _cursor_encode(
            datetime.fromtimestamp(start + limit, UTC), "snapshot", fingerprint
        )
        if more
        else None,
    }


@router.get("/snapshots/{snapshot_id}/export", operation_id="export_dataset_snapshot")
def export_snapshot(
    snapshot_id: uuid.UUID,
    db: Session = Depends(get_db),
    project_id: uuid.UUID = Depends(require_dataset_project),
):
    _snapshot(db, project_id, snapshot_id)
    rows = db.scalars(
        select(SnapshotCase)
        .where(SnapshotCase.snapshot_id == snapshot_id, SnapshotCase.project_id == project_id)
        .order_by(SnapshotCase.position)
    ).all()
    return _jsonl_response([row.content for row in rows])


@router.get("/traces/{trace_id}/case-template", operation_id="get_trace_case_template")
def trace_case_template(
    trace_id: str,
    principal: Principal = Depends(require_dataset_read),
    db: Session = Depends(get_db),
):
    trace = db.get(Trace, (_principal_project(principal), trace_id))
    if trace is None:
        raise ApiError(404, "not_found", "Trace not found.")
    spans = db.scalars(
        select(Span)
        .where(Span.project_id == _principal_project(principal), Span.trace_id == trace_id)
        .order_by(Span.started_at, Span.span_id)
    ).all()
    safe_spans = [
        {
            "name": span.name,
            "kind": span.kind,
            "status": span.status,
            "error_type": span.error_type,
            "model": span.model,
        }
        for span in spans
    ]
    return {
        "trace": {
            "root_name": trace.name,
            "environment": trace.environment,
            "status": trace.status,
            "spans": safe_spans,
            "session_id": trace.session_id,
            "duration_ms": trace.duration_ms,
        },
        "case": {"task": "customer_support", "input": {}, "source_trace_id": trace.trace_id},
    }


@router.get("/evaluators", operation_id="list_evaluators")
def evaluators(_principal: Principal = Depends(require_dataset_read)):
    return [
        {
            "name": item.name,
            "version": item.version,
            "description": item.description,
            "required_inputs": list(item.required_inputs),
            "config_schema": item.config_schema,
            "score_range": list(item.score_range),
            "default_threshold": item.default_pass_threshold,
            "explanation": item.score_explanation,
            "examples": [{"config": config, "score": score} for config, score in item.examples],
        }
        for item in list_evaluators()
    ]


@router.get("/judge-rubrics", operation_id="list_judge_rubrics")
def judge_rubrics(_principal: Principal = Depends(require_dataset_read)):
    return [
        {
            "name": rubric.name,
            "version": rubric.version,
            "scale": {"minimum": 1, "maximum": 5},
            "criteria": rubric.criteria,
        }
        for rubric in sorted(RUBRICS.values(), key=lambda value: value.name)
    ]
