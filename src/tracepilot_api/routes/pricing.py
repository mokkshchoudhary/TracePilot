# ruff: noqa: B008

from datetime import UTC
from uuid import UUID

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from tracepilot_api.db import get_db
from tracepilot_api.errors import ApiError
from tracepilot_api.models import ModelPrice, Project
from tracepilot_api.routes.identity import _org_permission
from tracepilot_api.schemas.pricing import PriceCloseIn, PriceIn, PriceOut
from tracepilot_api.security import Principal, require, require_project
from tracepilot_api.services.identity import record_audit

router = APIRouter(prefix="/v1/pricing", tags=["pricing"])


def _out(row: ModelPrice) -> PriceOut:
    return PriceOut(
        id=str(row.id),
        organization_id=str(row.organization_id) if row.organization_id else None,
        provider=row.provider,
        model=row.model,
        currency=row.currency,
        input_per_million=format(row.input_per_million, ".6f"),
        cached_input_per_million=format(row.cached_input_per_million, ".6f"),
        output_per_million=format(row.output_per_million, ".6f"),
        effective_from=row.effective_from,
        effective_to=row.effective_to,
        is_fictional=row.is_fictional,
    )


def _project_org(db: Session, project_id: UUID) -> UUID:
    project = db.get(Project, project_id)
    if project is None:
        raise ApiError(404, "not_found", "Project not found.")
    return project.organization_id


@router.get("", response_model=list[PriceOut], operation_id="list_model_prices")
def list_prices(
    db: Session = Depends(get_db),
    project_id: UUID = Depends(require_project),
    _permission=Depends(require("project:read")),
):
    organization_id = _project_org(db, project_id)
    rows = db.scalars(
        select(ModelPrice)
        .where(
            (ModelPrice.organization_id.is_(None)) | (ModelPrice.organization_id == organization_id)
        )
        .order_by(ModelPrice.provider, ModelPrice.model, ModelPrice.effective_from)
    ).all()
    return [_out(row) for row in rows]


@router.post("", response_model=PriceOut, status_code=201, operation_id="create_model_price")
def create_price(
    payload: PriceIn,
    principal: Principal = Depends(require("pricing:manage")),
    db: Session = Depends(get_db),
):
    project_id = principal.project_id
    if project_id is None or principal.kind != "session":
        raise ApiError(403, "forbidden", "Only an organization owner can manage prices.")
    if principal.user is None:
        raise ApiError(401, "unauthorized", "An account session is required.")
    organization_id = _project_org(db, project_id)
    _org_permission(db, principal, organization_id, "pricing:manage")
    row = ModelPrice(
        organization_id=organization_id,
        provider=payload.provider,
        model=payload.model,
        currency=payload.currency,
        input_per_million=payload.input_per_million,
        cached_input_per_million=payload.cached_input_per_million,
        output_per_million=payload.output_per_million,
        effective_from=payload.effective_from.astimezone(UTC),
        created_by=principal.user.id,
    )
    db.add(row)
    record_audit(
        db,
        organization_id=organization_id,
        actor_user_id=principal.user.id,
        action="pricing.created",
        target_type="model_price",
        target_id=str(row.id),
        metadata={"provider": row.provider, "model": row.model, "currency": row.currency},
    )
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        if "ex_model_price_no_overlap" in str(exc.orig):
            raise ApiError(
                409, "price_overlap", "This price interval overlaps an existing price."
            ) from None
        raise
    db.refresh(row)
    return _out(row)


@router.post("/{price_id}/close", response_model=PriceOut, operation_id="close_model_price")
def close_price(
    price_id: UUID,
    payload: PriceCloseIn,
    principal: Principal = Depends(require("pricing:manage")),
    db: Session = Depends(get_db),
):
    if principal.kind != "session" or principal.project_id is None:
        raise ApiError(403, "forbidden", "Only an organization owner can manage prices.")
    if principal.user is None:
        raise ApiError(401, "unauthorized", "An account session is required.")
    organization_id = _project_org(db, principal.project_id)
    _org_permission(db, principal, organization_id, "pricing:manage")
    row = db.get(ModelPrice, price_id)
    if row is None or row.organization_id != organization_id:
        raise ApiError(404, "not_found", "Price not found.")
    at = payload.effective_to.astimezone(UTC)
    if row.effective_to is not None or at <= row.effective_from:
        raise ApiError(
            409, "price_closed", "Only an open price interval can be closed after it starts."
        )
    row.effective_to = at
    record_audit(
        db,
        organization_id=organization_id,
        actor_user_id=principal.user.id,
        action="pricing.closed",
        target_type="model_price",
        target_id=str(row.id),
        metadata={"effective_to": at.isoformat()},
    )
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise ApiError(
            409, "price_overlap", "This price interval overlaps an existing price."
        ) from None
    db.refresh(row)
    return _out(row)
