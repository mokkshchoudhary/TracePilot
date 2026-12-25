# ruff: noqa: B008
"""Versioned prompts and experiment orchestration over durable evaluation runs."""

import csv
import difflib
import hashlib
import io
import json
import re
import uuid
from datetime import UTC, datetime
from decimal import Decimal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from tracepilot_api.config import get_settings
from tracepilot_api.db import get_db
from tracepilot_api.errors import ApiError
from tracepilot_api.jobs import _finish, dispatch_item
from tracepilot_api.models import (
    Dataset,
    DatasetSnapshot,
    EvaluationRun,
    Experiment,
    ExperimentArm,
    ModelPrice,
    Project,
    Prompt,
    PromptLabel,
    PromptLabelHistory,
    PromptVersion,
    RunItem,
    RunResult,
    SnapshotCase,
)
from tracepilot_api.routes.datasets import _audit
from tracepilot_api.security import Principal, require, require_dataset_read
from tracepilot_eval.evaluators import get as get_evaluator
from tracepilot_eval.judge import RUBRICS

router = APIRouter(prefix="/v1", tags=["prompts", "experiments"])
_PLACEHOLDER = re.compile(r"\{\{\s*([a-z_][a-z0-9_]{0,63})\s*\}\}")
_REF = re.compile(r"^([a-z0-9][a-z0-9_.-]{0,63})(?:@([1-9][0-9]*)|:([a-z]+)|-v([1-9][0-9]*))?$")


def _required_project(db: Session, project_id: uuid.UUID | None) -> Project:
    if project_id is None:
        raise ApiError(404, "not_found", "Project not found.")
    project = db.get(Project, project_id)
    if project is None:
        raise ApiError(404, "not_found", "Project not found.")
    return project


def _required_version(db: Session, version_id: uuid.UUID) -> PromptVersion:
    version = db.get(PromptVersion, version_id)
    if version is None:
        raise ApiError(404, "not_found", "Prompt version not found.")
    return version


def _required_run(db: Session, run_id: uuid.UUID) -> EvaluationRun:
    run = db.get(EvaluationRun, run_id)
    if run is None:
        raise ApiError(404, "not_found", "Evaluation run not found.")
    return run


def render_prompt(text: str, variables: list[str], values: dict) -> str:
    """Substitute declared placeholders literally; never interpret input as code."""
    missing = sorted(set(variables) - values.keys())
    if missing:
        raise ValueError("missing prompt variables: " + ", ".join(missing))
    declared = set(variables)
    return _PLACEHOLDER.sub(
        lambda match: str(values[match.group(1)]) if match.group(1) in declared else match.group(0),
        text,
    )


def seed_demo_prompts(project_id: uuid.UUID, factory: sessionmaker):
    """Idempotently install the offline support prompt comparison fixture."""
    texts = [
        "Use the order lookup tool when order details are needed. Cite supporting documents. "
        "Return JSON when relevant.",
        "When an order lookup is needed, call the tool; cite supporting documents and use JSON "
        "for structured answers.",
        "Answer the customer clearly and concisely. Do not add unnecessary detail.",
    ]
    with factory.begin() as db:
        prompt = db.scalar(
            select(Prompt).where(Prompt.project_id == project_id, Prompt.name == "support")
        )
        if prompt is None:
            prompt = Prompt(
                project_id=project_id,
                name="support",
                description="Synthetic support prompt comparison",
            )
            db.add(prompt)
            db.flush()
        for number, text_value in enumerate(texts, 1):
            if (
                db.scalar(
                    select(PromptVersion.id).where(
                        PromptVersion.prompt_id == prompt.id, PromptVersion.version == number
                    )
                )
                is None
            ):
                db.add(
                    PromptVersion(
                        project_id=project_id,
                        prompt_id=prompt.id,
                        version=number,
                        text=text_value,
                        variables=[],
                        change_note=f"Synthetic fixture v{number}",
                    )
                )
        db.flush()
        for label, number in (("production", 1), ("development", 2)):
            version = db.scalar(
                select(PromptVersion).where(
                    PromptVersion.prompt_id == prompt.id, PromptVersion.version == number
                )
            )
            current = db.get(PromptLabel, (prompt.id, label))
            if current is None:
                db.add(
                    PromptLabel(
                        project_id=project_id,
                        prompt_id=prompt.id,
                        label=label,
                        version_id=version.id,
                    )
                )


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PromptCreate(Strict):
    name: str = Field(pattern=r"^[a-z0-9][a-z0-9_.-]{0,63}$")
    text: str = Field(min_length=1, max_length=32768)
    variables: list[str] = Field(default_factory=list, max_length=64)
    description: str | None = Field(default=None, max_length=512)
    change_note: str | None = Field(default=None, max_length=500)

    @model_validator(mode="after")
    def vars_match(self):
        found = set(_PLACEHOLDER.findall(self.text))
        if (
            len(set(self.variables)) != len(self.variables)
            or any(not re.fullmatch(r"[a-z_][a-z0-9_]{0,63}", v) for v in self.variables)
            or found != set(self.variables)
        ):
            raise ValueError("Declared variables must exactly match prompt placeholders.")
        return self


class VersionCreate(Strict):
    text: str = Field(min_length=1, max_length=32768)
    variables: list[str] = Field(default_factory=list, max_length=64)
    change_note: str | None = Field(default=None, max_length=500)

    @model_validator(mode="after")
    def vars_match(self):
        if (
            len(set(self.variables)) != len(self.variables)
            or set(_PLACEHOLDER.findall(self.text)) != set(self.variables)
            or any(not re.fullmatch(r"[a-z_][a-z0-9_]{0,63}", v) for v in self.variables)
        ):
            raise ValueError("Declared variables must exactly match prompt placeholders.")
        return self


def _prompt(db, project_id, name):
    row = db.scalar(select(Prompt).where(Prompt.project_id == project_id, Prompt.name == name))
    if row is None:
        raise ApiError(404, "prompt_not_found", "Prompt not found.")
    return row


def _version_out(row, name):
    return {
        "id": str(row.id),
        "name": name,
        "version": row.version,
        "text": row.text,
        "variables": row.variables,
        "author_user_id": str(row.author_user_id) if row.author_user_id else None,
        "change_note": row.change_note,
        "created_at": row.created_at,
    }


def _version(db, prompt, number):
    row = db.scalar(
        select(PromptVersion).where(
            PromptVersion.prompt_id == prompt.id, PromptVersion.version == number
        )
    )
    if row is None:
        raise ApiError(404, "prompt_not_found", "Prompt version not found.")
    return row


def _selected(db, prompt, label=None, version=None):
    if version is not None:
        row = _version(db, prompt, version)
        return row, None
    if label not in {"development", "production"}:
        raise ApiError(422, "invalid_prompt_ref", "A label or version is required.")
    item = db.get(PromptLabel, (prompt.id, label))
    if item is None:
        raise ApiError(404, "prompt_not_found", "Prompt label not found.")
    return db.get(PromptVersion, item.version_id), label


@router.get("/prompts", operation_id="list_prompts")
def list_prompts(
    principal: Principal = Depends(require("prompts:read")), db: Session = Depends(get_db)
):
    rows = db.scalars(
        select(Prompt)
        .where(Prompt.project_id == principal.project_id)
        .order_by(Prompt.name)
        .limit(100)
    ).all()
    return {"items": [_prompt_summary(db, row) for row in rows]}


def _prompt_summary(db, row):
    versions = db.scalars(
        select(PromptVersion)
        .where(PromptVersion.prompt_id == row.id)
        .order_by(PromptVersion.version)
    ).all()
    labels = db.scalars(select(PromptLabel).where(PromptLabel.prompt_id == row.id)).all()
    return {
        "id": str(row.id),
        "name": row.name,
        "description": row.description,
        "latest_version": versions[-1].version if versions else None,
        "labels": {x.label: _required_version(db, x.version_id).version for x in labels},
        "created_at": row.created_at,
    }


@router.post("/prompts", status_code=201, operation_id="create_prompt")
def create_prompt(
    body: PromptCreate,
    principal: Principal = Depends(require("prompts:manage")),
    db: Session = Depends(get_db),
):
    project = _required_project(db, principal.project_id)
    prompt = Prompt(project_id=project.id, name=body.name, description=body.description)
    db.add(prompt)
    db.flush()
    version = PromptVersion(
        project_id=project.id,
        prompt_id=prompt.id,
        version=1,
        text=body.text,
        variables=body.variables,
        author_user_id=principal.user.id if principal.user else None,
        change_note=body.change_note,
    )
    db.add(version)
    _audit(
        db, project, principal, "prompt.created", "prompt", str(prompt.id), {"name": prompt.name}
    )
    db.commit()
    db.refresh(version)
    return {"prompt": _prompt_summary(db, prompt), "version": _version_out(version, prompt.name)}


@router.get("/prompts/{name}", operation_id="get_prompt")
def get_prompt(
    name: str,
    principal: Principal = Depends(require("prompts:read")),
    db: Session = Depends(get_db),
):
    return _prompt_summary(db, _prompt(db, principal.project_id, name))


@router.post("/prompts/{name}/versions", status_code=201, operation_id="create_prompt_version")
def create_version(
    name: str,
    body: VersionCreate,
    principal: Principal = Depends(require("prompts:manage")),
    db: Session = Depends(get_db),
):
    prompt = _prompt(db, principal.project_id, name)
    latest = (
        db.scalar(
            select(func.max(PromptVersion.version)).where(PromptVersion.prompt_id == prompt.id)
        )
        or 0
    )
    row = PromptVersion(
        project_id=prompt.project_id,
        prompt_id=prompt.id,
        version=latest + 1,
        text=body.text,
        variables=body.variables,
        author_user_id=principal.user.id if principal.user else None,
        change_note=body.change_note,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return _version_out(row, name)


@router.get("/prompts/{name}/versions", operation_id="list_prompt_versions")
def list_versions(
    name: str,
    principal: Principal = Depends(require("prompts:read")),
    db: Session = Depends(get_db),
):
    prompt = _prompt(db, principal.project_id, name)
    rows = db.scalars(
        select(PromptVersion)
        .where(PromptVersion.prompt_id == prompt.id)
        .order_by(PromptVersion.version)
    ).all()
    return {"items": [_version_out(x, name) for x in rows]}


@router.get("/prompts/{name}/versions/{number}", operation_id="get_prompt_version")
def get_version(
    name: str,
    number: int,
    principal: Principal = Depends(require("prompts:read")),
    db: Session = Depends(get_db),
):
    return _version_out(_version(db, _prompt(db, principal.project_id, name), number), name)


@router.get("/prompts/{name}/diff", operation_id="diff_prompt_versions")
def prompt_diff(
    name: str,
    from_: int = Query(alias="from", ge=1),
    to: int = Query(ge=1),
    principal: Principal = Depends(require("prompts:read")),
    db: Session = Depends(get_db),
):
    prompt = _prompt(db, principal.project_id, name)
    a, b = _version(db, prompt, from_), _version(db, prompt, to)
    lines = list(
        difflib.unified_diff(
            a.text.splitlines(),
            b.text.splitlines(),
            fromfile=f"{name}@{a.version}",
            tofile=f"{name}@{b.version}",
            lineterm="",
        )
    )
    return {
        "from": a.version,
        "to": b.version,
        "diff": "\n".join(lines),
        "hunks": [x for x in lines if x.startswith("@@")],
    }


@router.put("/prompts/{name}/labels/{label}", operation_id="move_prompt_label")
def move_label(
    name: str,
    label: str,
    body: dict,
    principal: Principal = Depends(require("prompts:manage")),
    db: Session = Depends(get_db),
):
    if (
        label not in {"development", "production"}
        or set(body) != {"version"}
        or not isinstance(body["version"], int)
    ):
        raise ApiError(422, "invalid_prompt_label", "A valid label and version are required.")
    prompt = _prompt(db, principal.project_id, name)
    db.execute(select(Prompt).where(Prompt.id == prompt.id).with_for_update())
    new = _version(db, prompt, body["version"])
    old = db.get(PromptLabel, (prompt.id, label))
    db.add(
        PromptLabelHistory(
            project_id=prompt.project_id,
            prompt_id=prompt.id,
            label=label,
            from_version_id=old.version_id if old else None,
            to_version_id=new.id,
            actor_user_id=principal.user.id if principal.user else None,
        )
    )
    if old:
        old.version_id, old.updated_by, old.updated_at = (
            new.id,
            principal.user.id if principal.user else None,
            datetime.now(UTC),
        )
    else:
        db.add(
            PromptLabel(
                project_id=prompt.project_id,
                prompt_id=prompt.id,
                label=label,
                version_id=new.id,
                updated_by=principal.user.id if principal.user else None,
            )
        )
    project = _required_project(db, prompt.project_id)
    old_version = _required_version(db, old.version_id).version if old else None
    _audit(
        db,
        project,
        principal,
        "prompt.label_moved",
        "prompt",
        str(prompt.id),
        {"label": label, "from_version": old_version, "to_version": new.version},
    )
    db.commit()
    return {"name": name, "label": label, "version": new.version}


@router.post("/prompts/{name}/labels/{label}/rollback", operation_id="rollback_prompt_label")
def rollback_label(
    name: str,
    label: str,
    principal: Principal = Depends(require("prompts:manage")),
    db: Session = Depends(get_db),
):
    prompt = _prompt(db, principal.project_id, name)
    current = db.get(PromptLabel, (prompt.id, label))
    history = db.scalars(
        select(PromptLabelHistory)
        .where(PromptLabelHistory.prompt_id == prompt.id, PromptLabelHistory.label == label)
        .order_by(PromptLabelHistory.created_at.desc())
    ).all()
    if current is None or len(history) < 2:
        raise ApiError(409, "rollback_unavailable", "No previous label version is available.")
    target = history[1].to_version_id
    db.add(
        PromptLabelHistory(
            project_id=prompt.project_id,
            prompt_id=prompt.id,
            label=label,
            from_version_id=current.version_id,
            to_version_id=target,
            actor_user_id=principal.user.id if principal.user else None,
        )
    )
    current.version_id = target
    current.updated_at = datetime.now(UTC)
    current.updated_by = principal.user.id if principal.user else None
    project = _required_project(db, prompt.project_id)
    _audit(
        db,
        project,
        principal,
        "prompt.label_moved",
        "prompt",
        str(prompt.id),
        {
            "label": label,
            "from_version": _required_version(db, history[0].to_version_id).version,
            "to_version": _required_version(db, target).version,
            "rollback": True,
        },
    )
    db.commit()
    return {"name": name, "label": label, "version": _required_version(db, target).version}


@router.get("/prompts/{name}/labels/{label}/history", operation_id="prompt_label_history")
def label_history(
    name: str,
    label: str,
    principal: Principal = Depends(require("prompts:read")),
    db: Session = Depends(get_db),
):
    prompt = _prompt(db, principal.project_id, name)
    rows = db.scalars(
        select(PromptLabelHistory)
        .where(PromptLabelHistory.prompt_id == prompt.id, PromptLabelHistory.label == label)
        .order_by(PromptLabelHistory.created_at)
    ).all()
    return {
        "items": [
            {
                "from_version": _required_version(db, x.from_version_id).version
                if x.from_version_id
                else None,
                "to_version": _required_version(db, x.to_version_id).version,
                "created_at": x.created_at,
            }
            for x in rows
        ]
    }


def _parse_ref(db, project_id, ref):
    legacy = re.fullmatch(r"([a-z0-9][a-z0-9_.-]*)-v([1-9][0-9]*)", ref or "")
    if legacy:
        name, version = legacy.groups()
        prompt = _prompt(db, project_id, name)
        return prompt, _version(db, prompt, int(version)), None
    match = _REF.fullmatch(ref or "")
    if not match:
        raise ApiError(404, "prompt_not_found", "Prompt reference not found.")
    name, at, label, v = match.groups()
    prompt = _prompt(db, project_id, name)
    if not at and not v and label is None:
        label = "production"
    row, actual_label = _selected(
        db, prompt, label=label, version=int(at or v) if at or v else None
    )
    return prompt, row, actual_label


@router.get("/prompts/{name}/resolve", operation_id="resolve_prompt")
def resolve_prompt(
    name: str,
    label: str | None = None,
    version: int | None = Query(None, ge=1),
    principal: Principal = Depends(require("prompts:read")),
    db: Session = Depends(get_db),
):
    if (label is None) == (version is None):
        raise ApiError(422, "invalid_prompt_ref", "Supply exactly one of label or version.")
    prompt = _prompt(db, principal.project_id, name)
    row, actual_label = _selected(db, prompt, label, version)
    return {
        "name": name,
        "version": row.version,
        "version_id": str(row.id),
        "label": actual_label,
        "text": row.text,
        "variables": row.variables,
        "ref": f"{name}@{row.version}",
    }


class ExperimentCreate(Strict):
    dataset: str
    provider: str = "mock"
    models: list[str] = Field(
        default_factory=lambda: ["mock-support-v1"], min_length=1, max_length=16
    )
    prompts: list[str] = Field(min_length=1, max_length=16)
    baseline: dict | None = None
    name: str | None = Field(default=None, max_length=128)
    params: dict = Field(default_factory=dict)
    evaluators: list[dict] | None = None
    judge_rubrics: list[dict] = Field(default_factory=list)
    seed: int = 1234

    @field_validator("judge_rubrics", mode="before")
    @classmethod
    def _null_rubrics(cls, value):
        # The CLI contract allows null for "no judge rubrics".
        return [] if value is None else value

    spending_limit: dict | None = None
    source: str | None = None


def _experiment_plan(body, project_id, db):
    pricing_snapshot = []
    match = re.fullmatch(r"([a-z0-9][a-z0-9_.-]{0,63})(?:@([1-9][0-9]*))?", body.dataset)
    if not match:
        raise ApiError(404, "dataset_not_found", "Dataset not found.")
    ds = db.scalar(
        select(Dataset).where(Dataset.project_id == project_id, Dataset.name == match.group(1))
    )
    if ds is None:
        raise ApiError(404, "dataset_not_found", "Dataset not found.")
    query = select(DatasetSnapshot).where(DatasetSnapshot.dataset_id == ds.id)
    query = (
        query.where(DatasetSnapshot.version == int(match.group(2)))
        if match.group(2)
        else query.order_by(DatasetSnapshot.version.desc())
    )
    snapshot = db.scalar(query.limit(1))
    if snapshot is None:
        raise ApiError(404, "dataset_not_found", "Dataset snapshot not found.")
    prompt_refs = list(body.prompts)
    if body.baseline and body.baseline.get("prompt") and body.baseline["prompt"] not in prompt_refs:
        prompt_refs.insert(0, body.baseline["prompt"])
    prompts = [_parse_ref(db, project_id, ref) for ref in prompt_refs]
    models = body.models
    if body.baseline and body.baseline.get("model") and body.baseline["model"] not in models:
        models = [body.baseline["model"], *models]
    if body.provider == "ollama" and not get_settings().enable_live_providers:
        raise ApiError(422, "provider_unavailable", "Live model providers are disabled.")
    if body.provider not in {"mock", "ollama"}:
        if body.spending_limit is None:
            raise ApiError(
                402, "budget_required", "A spending limit is required for paid configurations."
            )
        project = db.get(Project, project_id)
        prices = []
        for model in models:
            row = db.scalar(
                select(ModelPrice)
                .where(
                    ModelPrice.provider == body.provider,
                    ModelPrice.model == model,
                    ModelPrice.effective_from <= datetime.now(UTC),
                    (
                        ModelPrice.effective_to.is_(None)
                        | (ModelPrice.effective_to > datetime.now(UTC))
                    ),
                    (
                        ModelPrice.organization_id.is_(None)
                        | (ModelPrice.organization_id == project.organization_id)
                    ),
                )
                .order_by(ModelPrice.organization_id.desc().nulls_last())
                .limit(1)
            )
            if row is None:
                raise ApiError(
                    402, "unknown_price", "No price is available for this provider configuration."
                )
            prices.append(
                {
                    "provider": body.provider,
                    "model": model,
                    "currency": row.currency,
                    "input_per_million": str(row.input_per_million),
                    "output_per_million": str(row.output_per_million),
                    "cached_input_per_million": str(row.cached_input_per_million),
                }
            )
        if len({p["currency"] for p in prices}) > 1:
            raise ApiError(
                422, "currency_mismatch", "Experiment model prices must use one currency."
            )
        requested_currency = body.spending_limit.get("currency", "USD").upper()
        if requested_currency != prices[0]["currency"]:
            raise ApiError(
                422, "currency_mismatch", "Spending limit currency must match model prices."
            )
        pricing_snapshot = prices
    evals = body.evaluators or [{"name": "task_completion", "version": "1", "config": {}}]
    for spec in evals:
        try:
            get_evaluator(spec["name"], spec.get("version", "1"))
        except (KeyError, TypeError):
            raise ApiError(422, "invalid_evaluator", "Evaluator is unavailable.") from None
    for spec in body.judge_rubrics:
        if spec.get("name") not in RUBRICS or RUBRICS[spec["name"]].version != str(
            spec.get("version", "1")
        ):
            raise ApiError(422, "invalid_rubric", "Judge rubric is unavailable.")
    count = snapshot.case_count
    combos = [
        (ref, p, v, model)
        for ref, (p, v, _label), model in (
            (ref, item, model)
            for ref, item in zip(prompt_refs, prompts, strict=True)
            for model in models
        )
    ]
    return snapshot, combos, evals, count, pricing_snapshot


def _estimate(body, combos, cases, pricing_snapshot=None):
    amount = Decimal("0")
    snapshot = pricing_snapshot or []
    for _, _, version, model in combos:
        price = next((p for p in snapshot if p["model"] == model), None)
        if price:
            input_tokens = len(version.text)
            output_tokens = int(body.params.get("max_tokens", 1024))
            amount += (
                cases
                * (
                    Decimal(input_tokens) * Decimal(price["input_per_million"])
                    + Decimal(output_tokens) * Decimal(price["output_per_million"])
                )
                / Decimal(1_000_000)
            )
    return {
        "currency": body.spending_limit.get("currency", "USD") if body.spending_limit else "USD",
        "amount": str(amount.quantize(Decimal("0.000001"))),
        "unknown_prices": [],
    }


@router.post("/experiments/preview", operation_id="preview_experiment")
def preview_experiment(
    body: ExperimentCreate,
    principal: Principal = Depends(require("experiments:run")),
    db: Session = Depends(get_db),
):
    snapshot, combos, _, cases, prices = _experiment_plan(body, principal.project_id, db)
    judges = len(body.judge_rubrics)
    return {
        "cases": cases,
        "configurations": len(combos),
        "primary_calls": cases * len(combos),
        "judge_calls": cases * len(combos) * judges,
        "estimate": _estimate(body, combos, cases, prices),
    }


def _out_status(arms, db):
    states = [db.get(EvaluationRun, arm.run_id).status for arm in arms]
    if all(state in {"succeeded", "failed", "cancelled"} for state in states):
        return (
            "failed"
            if "failed" in states
            else ("cancelled" if "cancelled" in states else "succeeded")
        )
    return "running" if "running" in states else "queued"


@router.post("/experiments", status_code=202, operation_id="create_experiment")
def create_experiment(
    body: ExperimentCreate,
    principal: Principal = Depends(require("experiments:run")),
    db: Session = Depends(get_db),
):
    result, item_ids = persist_experiment(body, principal, db)
    for item_id in item_ids:
        dispatch_item(item_id)
    return result


def persist_experiment(
    body: ExperimentCreate, principal: Principal, db: Session
) -> tuple[dict, list[uuid.UUID]]:
    """Freeze and commit an experiment; the caller decides how its items are executed."""
    snapshot, combos, evals, cases, prices = _experiment_plan(body, principal.project_id, db)
    estimate = _estimate(body, combos, cases, prices)
    manifest = {
        "dataset_snapshot_id": str(snapshot.id),
        "dataset": snapshot.name,
        "content_digest": snapshot.content_digest,
        "provider": body.provider,
        "models": body.models,
        "prompts": [],
        "evaluators": evals,
        "judge_rubrics": body.judge_rubrics,
        "seed": body.seed,
        "application_version": {"package": "0.1.0", "git_commit": None},
        "pricing_snapshot": prices,
        "estimated_cost": estimate["amount"],
    }
    prompt_manifest = []
    experiment = Experiment(
        project_id=principal.project_id,
        name=body.name,
        manifest=manifest,
        request=body.model_dump(mode="json"),
        currency=estimate["currency"],
        budget_limit=Decimal(str(body.spending_limit["amount"])) if body.spending_limit else None,
        created_by=principal.user.id if principal.user else None,
    )
    db.add(experiment)
    db.flush()
    all_items = []
    arms = []
    snap_cases = db.scalars(
        select(SnapshotCase)
        .where(SnapshotCase.snapshot_id == snapshot.id)
        .order_by(SnapshotCase.position)
    ).all()
    for ref, prompt, version, model in combos:
        text_digest = hashlib.sha256(version.text.encode()).hexdigest()
        config = {
            "provider": body.provider,
            "model": model,
            "params": body.params,
            "prompt_text": version.text,
            "evaluators": evals,
            "judge_rubrics": body.judge_rubrics,
            "seed": body.seed,
            "experiment_id": str(experiment.id),
            "prompt_ref": f"{prompt.name}@{version.version}",
        }
        digest = hashlib.sha256(
            json.dumps(config, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        run = EvaluationRun(
            project_id=principal.project_id,
            snapshot_id=snapshot.id,
            name=f"{prompt.name}@{version.version}|{model}",
            config=config,
            config_digest=digest,
            status="queued",
            total_cases=cases,
            created_by=principal.user.id if principal.user else None,
        )
        db.add(run)
        db.flush()
        items = [
            RunItem(
                project_id=principal.project_id,
                run_id=run.id,
                position=c.position,
                external_id=c.external_id,
                content=c.content,
                status="queued",
            )
            for c in snap_cases
        ]
        db.add_all(items)
        all_items.extend(items)
        arm = f"{ref}|{model}"
        arms.append(
            ExperimentArm(
                experiment_id=experiment.id,
                project_id=principal.project_id,
                run_id=run.id,
                arm=arm,
                prompt_ref=ref,
                prompt_version_id=version.id,
                model=model,
                estimated_cost=Decimal("0"),
            )
        )
        prompt_manifest.append(
            {
                "ref": ref,
                "canonical_ref": f"{prompt.name}@{version.version}",
                "version_id": str(version.id),
                "text_sha256": text_digest,
                "model": model,
                "provider": body.provider,
                "params": body.params,
            }
        )
    db.add_all(arms)
    experiment.manifest = {**manifest, "prompts": prompt_manifest}
    db.commit()
    result = {
        "id": str(experiment.id),
        "status": "queued",
        "work": {
            "cases": cases,
            "configurations": len(combos),
            "primary_calls": len(all_items),
            "judge_calls": cases * len(combos) * len(body.judge_rubrics),
        },
        "estimate": estimate,
    }
    return result, [item.id for item in all_items]


def _exp(db, project_id, eid):
    row = db.scalar(
        select(Experiment).where(Experiment.id == eid, Experiment.project_id == project_id)
    )
    if row is None:
        raise ApiError(404, "not_found", "Experiment not found.")
    return row


def _arms(db, exp):
    """Chosen baseline first, then the order the experiment was requested in."""
    rows = db.scalars(select(ExperimentArm).where(ExperimentArm.experiment_id == exp.id)).all()
    requested = [f"{p['ref']}|{p['model']}" for p in exp.manifest.get("prompts", [])]
    chosen = (exp.request or {}).get("baseline") or {}
    baseline = f"{chosen.get('prompt')}|{chosen.get('model')}"
    return sorted(rows, key=lambda a: (a.arm != baseline, requested.index(a.arm), a.arm))


def _experiment_out(db, exp, include_manifest=True):
    arms = _arms(db, exp)
    status = _out_status(arms, db)
    progress = []
    for arm in arms:
        run = _required_run(db, arm.run_id)
        progress.append(
            {
                "arm": arm.arm,
                "run_id": str(run.id),
                "status": run.status,
                "total_cases": run.total_cases,
                "succeeded": run.succeeded,
                "failed": run.failed,
                "cancelled": run.cancelled,
                "skipped": run.skipped,
            }
        )
    skipped_budget_items = (
        db.scalar(
            select(func.count())
            .select_from(RunItem)
            .join(ExperimentArm, ExperimentArm.run_id == RunItem.run_id)
            .where(ExperimentArm.experiment_id == exp.id, RunItem.status == "skipped")
        )
        or 0
    )
    result = {
        "id": str(exp.id),
        "status": status,
        "work": {
            "configurations": len(arms),
            "primary_calls": sum(db.get(EvaluationRun, a.run_id).total_cases for a in arms),
        },
        "estimate": {
            "currency": exp.currency,
            "amount": exp.manifest.get("estimated_cost", "0.000000"),
            "unknown_prices": [],
        },
        "arms": progress,
        "created_at": exp.created_at,
        "budget": {
            "currency": exp.currency,
            "limit": format(exp.budget_limit, ".6f") if exp.budget_limit is not None else None,
            "reserved": format(exp.budget_reserved, ".6f"),
            "spent": format(exp.budget_spent, ".6f"),
            "remaining": format(
                max(Decimal("0"), exp.budget_limit - exp.budget_reserved - exp.budget_spent),
                ".6f",
            )
            if exp.budget_limit is not None
            else None,
            "exhausted": exp.budget_limit is not None
            and (
                skipped_budget_items > 0
                or exp.budget_limit - exp.budget_reserved - exp.budget_spent <= 0
            ),
            "skipped_budget_items": skipped_budget_items,
        },
    }
    if include_manifest:
        result["manifest"] = exp.manifest
    return result


@router.get("/experiments", operation_id="list_experiments")
def list_experiments(
    cursor: int = Query(0, ge=0),
    limit: int = Query(20, ge=1, le=100),
    principal: Principal = Depends(require_dataset_read),
    db: Session = Depends(get_db),
):
    rows = db.scalars(
        select(Experiment)
        .where(Experiment.project_id == principal.project_id)
        .order_by(Experiment.created_at.desc(), Experiment.id.desc())
        .offset(cursor)
        .limit(limit + 1)
    ).all()
    more = len(rows) > limit
    rows = rows[:limit]
    return {
        "items": [_experiment_out(db, x, False) for x in rows],
        "next_cursor": cursor + limit if more else None,
    }


@router.get("/experiments/{experiment_id}", operation_id="get_experiment")
def get_experiment(
    experiment_id: uuid.UUID,
    principal: Principal = Depends(require_dataset_read),
    db: Session = Depends(get_db),
):
    return _experiment_out(db, _exp(db, principal.project_id, experiment_id))


def _case_arm_rows(db, arm):
    return db.execute(
        select(RunItem, RunResult)
        .outerjoin(RunResult, RunResult.run_item_id == RunItem.id)
        .where(RunItem.run_id == arm.run_id)
        .order_by(RunItem.position)
    ).all()


@router.get("/experiments/{experiment_id}/comparison", operation_id="compare_experiment")
def compare_experiment(
    experiment_id: uuid.UUID,
    baseline: str,
    candidate: str,
    principal: Principal = Depends(require_dataset_read),
    db: Session = Depends(get_db),
):
    exp = _exp(db, principal.project_id, experiment_id)
    arms = {x.arm: x for x in _arms(db, exp)}
    selected = []
    for name in (baseline, candidate):
        if name not in arms:
            raise ApiError(404, "not_found", "Experiment arm not found.")
        selected.append(arms[name])
    outputs = []
    raw = []
    for arm in selected:
        run = _required_run(db, arm.run_id)
        items = db.scalars(
            select(RunItem).where(RunItem.run_id == run.id).order_by(RunItem.position)
        ).all()
        results = {
            i.id: db.scalars(select(RunResult).where(RunResult.run_item_id == i.id)).all()
            for i in items
        }
        scored = []
        task = []
        quality = []
        for item in items:
            rs = results[item.id]
            tc = [
                float(r.score)
                for r in rs
                if r.kind == "evaluator"
                and r.name == "task_completion"
                and not r.skipped
                and r.score is not None
            ]
            scores = [float(r.score) for r in rs if not r.skipped and r.score is not None]
            if tc:
                task.extend(tc)
            if scores:
                quality.extend(scores)
                scored.append(item.external_id)
            raw.append(
                {
                    "external_id": item.external_id,
                    "arm": arm.arm,
                    "prompt_ref": arm.prompt_ref,
                    "model": arm.model,
                    "status": item.status,
                    "task_completion": tc[0] if tc else None,
                    "quality": sum(scores) / len(scores) if scores else None,
                    "latency_ms": item.latency_ms,
                    "cost": 0.0,
                }
            )
        outputs.append(
            {
                "arm": arm.arm,
                "metrics": {
                    "cases": len(items),
                    "scored": len(scored),
                    "task_completion": sum(task) / len(task) if task else None,
                    "error_rate": run.failed / len(items) if items else None,
                    "latency_p95_ms": float(
                        db.scalar(
                            select(
                                func.percentile_cont(0.95).within_group(RunItem.latency_ms)
                            ).where(RunItem.run_id == run.id)
                        )
                        or 0
                    ),
                    "quality_mean": sum(quality) / len(quality) if quality else None,
                    "cost": 0.0,
                },
            }
        )
    by = {
        name: {x["external_id"]: x for x in raw if x["arm"] == name}
        for name in (baseline, candidate)
    }
    matching = set(by[baseline]) & set(by[candidate])
    regressed = []
    improved = []
    for cid in sorted(matching):
        b, c = by[baseline][cid], by[candidate][cid]
        if (
            b["task_completion"] == 1
            and c["task_completion"] is not None
            and c["task_completion"] < 1
        ):
            regressed.append(cid)
        if (
            c["task_completion"] == 1
            and b["task_completion"] is not None
            and b["task_completion"] < 1
        ):
            improved.append(cid)
    bq = outputs[0]["metrics"]["quality_mean"]
    cq = outputs[1]["metrics"]["quality_mean"]
    pair = {
        "matched": len(matching),
        "matched_cases": len(matching),
        "unmatched_baseline": len(set(by[baseline]) - matching),
        "unmatched_candidate": len(set(by[candidate]) - matching),
        "quality_delta": cq - bq if cq is not None and bq is not None else None,
        "task_completion_delta": (
            outputs[1]["metrics"]["task_completion"] - outputs[0]["metrics"]["task_completion"]
        )
        if outputs[0]["metrics"]["task_completion"] is not None
        and outputs[1]["metrics"]["task_completion"] is not None
        else None,
        "regressed_case_ids": regressed,
        "improved_case_ids": improved,
    }
    missing = []
    for a, o in zip(selected, outputs, strict=True):
        if _required_run(db, a.run_id).status not in {"succeeded", "failed", "cancelled"}:
            missing.append(f"arm {a.arm} is not finished")
        if o["metrics"]["scored"] == 0:
            missing.append(f"arm {a.arm} has no scored cases")
    skipped_budget = (
        db.scalar(
            select(func.count())
            .select_from(RunItem)
            .join(ExperimentArm, ExperimentArm.run_id == RunItem.run_id)
            .where(ExperimentArm.experiment_id == exp.id, RunItem.status == "skipped")
        )
        or 0
    )
    if skipped_budget:
        missing.append(
            f"{skipped_budget} item(s) skipped because the experiment budget was exhausted"
        )
    distributions = {
        name: {
            "buckets": [
                {"min": 0, "max": 0.2, "count": 0},
                {"min": 0.2, "max": 0.4, "count": 0},
                {"min": 0.4, "max": 0.6, "count": 0},
                {"min": 0.6, "max": 0.8, "count": 0},
                {"min": 0.8, "max": 1, "count": 0},
            ]
        }
        for name in (baseline, candidate)
    }
    for row in raw:
        if row["quality"] is not None:
            bucket = min(4, int(row["quality"] * 5))
            distributions[row["arm"]]["buckets"][bucket]["count"] += 1
    return {
        "arms": outputs,
        "pair": pair,
        "score_distributions": distributions,
        "missing_evidence": missing,
    }


@router.post("/experiments/{experiment_id}/cancel", operation_id="cancel_experiment")
def cancel_experiment(
    experiment_id: uuid.UUID,
    principal: Principal = Depends(require("experiments:run")),
    db: Session = Depends(get_db),
):
    exp = _exp(db, principal.project_id, experiment_id)
    for arm in _arms(db, exp):
        run = _required_run(db, arm.run_id)
        if run.status not in {"succeeded", "failed", "cancelled"}:
            run.cancel_requested_at = datetime.now(UTC)
            db.query(RunItem).filter(RunItem.run_id == run.id, RunItem.status == "queued").update(
                {"status": "cancelled", "finished_at": datetime.now(UTC)}, synchronize_session=False
            )
            _finish(db, run)
    db.commit()
    return _experiment_out(db, exp)


@router.get("/experiments/{experiment_id}/export.json", operation_id="export_experiment_json")
def export_json(
    experiment_id: uuid.UUID,
    baseline: str | None = None,
    candidate: str | None = None,
    principal: Principal = Depends(require_dataset_read),
    db: Session = Depends(get_db),
):
    exp = _exp(db, principal.project_id, experiment_id)
    arms = _arms(db, exp)
    rows = []
    for a in arms:
        for item, _ in _case_arm_rows(db, a):
            rs = db.scalars(select(RunResult).where(RunResult.run_item_id == item.id)).all()
            scores = [float(x.score) for x in rs if x.score is not None and not x.skipped]
            tc = [float(x.score) for x in rs if x.name == "task_completion" and x.score is not None]
            rows.append(
                {
                    "external_id": item.external_id,
                    "arm": a.arm,
                    "prompt_ref": a.prompt_ref,
                    "model": a.model,
                    "status": item.status,
                    "task_completion": tc[0] if tc else None,
                    "quality": sum(scores) / len(scores) if scores else None,
                    "latency_ms": item.latency_ms,
                    "cost": 0.0,
                }
            )
    return {"items": rows}


@router.get("/experiments/{experiment_id}/export.csv", operation_id="export_experiment_csv")
def export_csv(
    experiment_id: uuid.UUID,
    principal: Principal = Depends(require_dataset_read),
    db: Session = Depends(get_db),
):
    data = export_json(experiment_id, None, None, principal, db)["items"]
    out = io.StringIO()
    fields = [
        "external_id",
        "arm",
        "prompt_ref",
        "model",
        "status",
        "task_completion",
        "quality",
        "latency_ms",
        "cost",
    ]
    writer = csv.DictWriter(out, fieldnames=fields, lineterminator="\r\n")
    writer.writeheader()
    for row in data:
        safe = {
            k: (
                "'" + v
                if isinstance(v, str) and v.startswith(("=", "+", "-", "@", "\t", "\r"))
                else v
            )
            for k, v in row.items()
        }
        writer.writerow(safe)
    from fastapi.responses import Response

    return Response(out.getvalue(), media_type="text/csv; charset=utf-8")


@router.post("/experiments/{experiment_id}/rerun", status_code=202, operation_id="rerun_experiment")
def rerun_experiment(
    experiment_id: uuid.UUID,
    principal: Principal = Depends(require("experiments:run")),
    db: Session = Depends(get_db),
):
    exp = _exp(db, principal.project_id, experiment_id)
    body = ExperimentCreate.model_validate(exp.request)
    body.dataset = exp.manifest["dataset"]
    body.prompts = list(dict.fromkeys(x["canonical_ref"] for x in exp.manifest["prompts"]))
    body.models = list(dict.fromkeys(x["model"] for x in exp.manifest["prompts"]))
    body.provider = exp.manifest["provider"]
    body.evaluators = exp.manifest["evaluators"]
    body.judge_rubrics = exp.manifest["judge_rubrics"]
    body.seed = exp.manifest["seed"]
    return create_experiment(body, principal, db)
