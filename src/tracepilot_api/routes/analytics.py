# ruff: noqa: B008, S608

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy import text
from sqlalchemy.orm import Session

from tracepilot_api.db import get_db
from tracepilot_api.errors import ApiError
from tracepilot_api.models import Project
from tracepilot_api.security import require, require_project

router = APIRouter(prefix="/v1/analytics", tags=["analytics"])


def _filters(start_from, start_to):
    for value in (start_from, start_to):
        if value is not None and value.tzinfo is None:
            raise ApiError(422, "invalid_request", "Date filters must include a timezone.")
    lo = start_from.astimezone(UTC) if start_from else None
    hi = start_to.astimezone(UTC) if start_to else None
    if lo and hi and lo >= hi:
        raise ApiError(422, "invalid_request", "start_from must be earlier than start_to.")
    return lo, hi


def _params(db, project_id, environment, service, start_from, start_to):
    project = db.get(Project, project_id)
    if project is None:
        raise ApiError(404, "not_found", "Project not found.")
    lo, hi = _filters(start_from, start_to)
    return {
        "project_id": project_id,
        "organization_id": project.organization_id,
        "environment": environment,
        "service": service,
        "start_from": lo,
        "start_to": hi,
    }


def _trace_where(alias="t"):
    return (
        f"{alias}.project_id=:project_id "
        f"AND (CAST(:environment AS text) IS NULL OR {alias}.environment=:environment) "
        f"AND (CAST(:service AS text) IS NULL OR {alias}.service=:service) "
        f"AND (CAST(:start_from AS timestamptz) IS NULL OR {alias}.started_at>=:start_from) "
        f"AND (CAST(:start_to AS timestamptz) IS NULL OR {alias}.started_at<:start_to)"
    )


_COST_CTE = """
WITH scoped AS (
 SELECT s.*, t.environment, t.session_id, t.service, t.started_at AS root_started_at
 FROM spans s JOIN traces t USING (project_id, trace_id)
 WHERE t.project_id=:project_id
   AND (CAST(:environment AS text) IS NULL OR t.environment=:environment)
   AND (CAST(:service AS text) IS NULL OR t.service=:service)
   AND (CAST(:start_from AS timestamptz) IS NULL OR t.started_at>=:start_from)
   AND (CAST(:start_to AS timestamptz) IS NULL OR t.started_at<:start_to) AND s.kind='llm'
), priced AS (
 SELECT s.*, p.currency,
   CASE WHEN s.input_tokens IS NOT NULL AND s.output_tokens IS NOT NULL AND p.id IS NOT NULL THEN
    ((s.input_tokens-COALESCE(s.cached_input_tokens,0))*p.input_per_million
      + COALESCE(s.cached_input_tokens,0)*p.cached_input_per_million
      + s.output_tokens*p.output_per_million)/1000000
   END AS amount,
   (s.input_tokens IS NOT NULL AND s.output_tokens IS NOT NULL AND p.id IS NOT NULL) AS is_priced
 FROM scoped s
 LEFT JOIN LATERAL (
   SELECT mp.* FROM model_prices mp
   WHERE mp.provider=s.provider AND mp.model=s.model
     AND (mp.organization_id=:organization_id OR mp.organization_id IS NULL)
     AND mp.effective_from<=s.started_at
     AND (mp.effective_to IS NULL OR s.started_at<mp.effective_to)
   ORDER BY (mp.organization_id IS NOT NULL) DESC LIMIT 1
 ) p ON true
)
"""


def _currency_rows(rows):
    return [{"currency": row[0], "amount": format(row[1] or Decimal(0), "f")} for row in rows]


@router.get("/overview", operation_id="analytics_overview")
def overview(
    environment: str | None = Query(None, max_length=32),
    service: str | None = Query(None, max_length=64),
    start_from: datetime | None = None,
    start_to: datetime | None = None,
    db: Session = Depends(get_db),
    project_id: UUID = Depends(require_project),
    _permission=Depends(require("project:read")),
):
    p = _params(db, project_id, environment, service, start_from, start_to)
    roots = (
        db.execute(
            text(f"""
      SELECT count(*) AS requests, count(*) FILTER (WHERE status='error') AS errors,
       percentile_cont(0.50) WITHIN GROUP (ORDER BY duration_ms) AS p50,
       percentile_cont(0.95) WITHIN GROUP (ORDER BY duration_ms) AS p95,
       percentile_cont(0.99) WITHIN GROUP (ORDER BY duration_ms) AS p99
      FROM traces t WHERE {_trace_where()}
    """),
            p,
        )
        .mappings()
        .one()
    )
    tokens = (
        db.execute(
            text(
                _COST_CTE
                + """
      SELECT count(*) FILTER (WHERE input_tokens IS NOT NULL OR output_tokens IS NOT NULL) AS seen,
       sum(input_tokens) AS input, sum(cached_input_tokens) AS cached_input,
       sum(output_tokens) AS output
      FROM priced
    """
            ),
            p,
        )
        .mappings()
        .one()
    )
    costs = db.execute(
        text(
            _COST_CTE
            + """
      SELECT currency, sum(amount) AS amount, count(*) FILTER (WHERE is_priced) AS priced,
       count(*) FILTER (WHERE NOT is_priced) AS unpriced FROM priced
      GROUP BY currency ORDER BY currency
    """
        ),
        p,
    ).all()
    priced_count = sum(row[2] for row in costs)
    unpriced_count = sum(row[3] for row in costs)
    seen = tokens["seen"] > 0
    token_input = tokens["input"] if seen else None
    token_cached = tokens["cached_input"] if seen else None
    token_output = tokens["output"] if seen else None
    quality = (
        db.execute(
            text("""
      WITH latest AS (
        SELECT r.id FROM runs r WHERE r.project_id=:project_id AND r.status='succeeded'
          AND (CAST(:start_from AS timestamptz) IS NULL OR r.finished_at>=:start_from)
          AND (CAST(:start_to AS timestamptz) IS NULL OR r.finished_at<:start_to)
        ORDER BY r.finished_at DESC, r.id DESC LIMIT 1
      )
      SELECT avg(rr.score) AS mean_score, count(rr.score) AS scored,
        count(DISTINCT ri.id) AS denominator
      FROM latest JOIN run_items ri ON ri.run_id=latest.id
      JOIN run_results rr ON rr.run_item_id=ri.id
      WHERE rr.kind='evaluator' AND rr.name='task_completion' AND rr.skipped=false
    """),
            p,
        )
        .mappings()
        .one()
    )
    return {
        "request_count": roots["requests"],
        "error_count": roots["errors"],
        "error_rate": roots["errors"] / roots["requests"] if roots["requests"] else None,
        "latency_ms": {"p50": roots["p50"], "p95": roots["p95"], "p99": roots["p99"]},
        "tokens": {
            "input": token_input,
            "cached_input": token_cached,
            "output": token_output,
            "total": (token_input or 0) + (token_output or 0) if seen else None,
        },
        "cost": {
            "by_currency": _currency_rows([(r[0], r[1]) for r in costs if r[0] is not None]),
            "priced_span_count": priced_count,
            "unpriced_span_count": unpriced_count,
            "partial": unpriced_count > 0,
        },
        "quality": {
            "mean_score": float(quality["mean_score"])
            if quality["mean_score"] is not None
            else None,
            "scored_count": quality["scored"] or 0,
            "sampled_denominator": quality["denominator"] or 0,
            "rule": "latest succeeded run in the selected time range; task_completion evaluator",
        },
        "filters": {
            "environment": environment,
            "service": service,
            "start_from": p["start_from"],
            "start_to": p["start_to"],
        },
    }


@router.get("/models", operation_id="analytics_models")
def models(
    environment: str | None = Query(None, max_length=32),
    service: str | None = Query(None, max_length=64),
    start_from: datetime | None = None,
    start_to: datetime | None = None,
    db: Session = Depends(get_db),
    project_id: UUID = Depends(require_project),
    _permission=Depends(require("project:read")),
):
    p = _params(db, project_id, environment, service, start_from, start_to)
    rows = (
        db.execute(
            text(
                _COST_CTE
                + """
      SELECT COALESCE(provider,'unknown') AS provider, COALESCE(model,'unknown') AS model,
       count(*) AS span_count, count(*) FILTER (WHERE status='error') AS error_count,
       sum(input_tokens) AS input_tokens, sum(cached_input_tokens) AS cached_input_tokens,
       sum(output_tokens) AS output_tokens,
       percentile_cont(0.50) WITHIN GROUP
        (ORDER BY extract(epoch FROM ended_at-started_at)*1000) AS p50,
       percentile_cont(0.95) WITHIN GROUP
        (ORDER BY extract(epoch FROM ended_at-started_at)*1000) AS p95
      FROM priced GROUP BY provider, model ORDER BY span_count DESC, provider, model LIMIT 100
    """
            ),
            p,
        )
        .mappings()
        .all()
    )
    cost_rows = db.execute(
        text(
            _COST_CTE
            + """
      SELECT COALESCE(provider,'unknown') AS provider, COALESCE(model,'unknown') AS model,
       currency, sum(amount) amount, count(*) FILTER (WHERE is_priced) priced,
       count(*) FILTER (WHERE NOT is_priced) unpriced
      FROM priced GROUP BY provider, model, currency
    """
        ),
        p,
    ).all()
    grouped: dict[tuple[str, str], dict[str, Any]] = {}
    for provider, model, currency, amount, priced, unpriced in cost_rows:
        key = (provider or "unknown", model or "unknown")
        item = grouped.setdefault(
            key, {"by_currency": [], "priced_span_count": 0, "unpriced_span_count": 0}
        )
        if currency:
            item["by_currency"].append(
                {"currency": currency, "amount": format(amount or Decimal(0), "f")}
            )
        item["priced_span_count"] += priced
        item["unpriced_span_count"] += unpriced
    result = []
    for row in rows:
        key = (row["provider"], row["model"])
        item = grouped.get(
            key,
            {"by_currency": [], "priced_span_count": 0, "unpriced_span_count": row["span_count"]},
        )
        input_count, output_count = row["input_tokens"], row["output_tokens"]
        result.append(
            {
                "provider": key[0],
                "model": key[1],
                "span_count": row["span_count"],
                "error_count": row["error_count"],
                "error_rate": row["error_count"] / row["span_count"],
                "tokens": {
                    "input": input_count,
                    "cached_input": row["cached_input_tokens"],
                    "output": output_count,
                    "total": (input_count or 0) + (output_count or 0)
                    if input_count is not None or output_count is not None
                    else None,
                },
                "latency_ms": {"p50": row["p50"], "p95": row["p95"]},
                "cost": item | {"partial": item["unpriced_span_count"] > 0},
            }
        )
    return result


@router.get("/costs", operation_id="analytics_costs")
def costs(
    group_by: str = Query(..., pattern="^(model|service|session|prompt_version|environment)$"),
    environment: str | None = Query(None, max_length=32),
    service: str | None = Query(None, max_length=64),
    start_from: datetime | None = None,
    start_to: datetime | None = None,
    db: Session = Depends(get_db),
    project_id: UUID = Depends(require_project),
    _permission=Depends(require("project:read")),
):
    p = _params(db, project_id, environment, service, start_from, start_to)
    expressions = {
        "model": "COALESCE(provider,'unknown') || '/' || COALESCE(model,'unknown')",
        "service": "COALESCE(service,'unknown')",
        "session": "COALESCE(session_id,'unknown')",
        "prompt_version": "COALESCE(prompt_version,'unknown')",
        "environment": "environment",
    }
    expression = expressions[group_by]
    rows = (
        db.execute(
            text(
                _COST_CTE
                + f"""
      SELECT {expression} AS key, count(DISTINCT trace_id) AS request_count,
       sum(input_tokens) input_tokens, sum(cached_input_tokens) cached_input_tokens,
       sum(output_tokens) output_tokens, currency, sum(amount) amount,
       count(*) FILTER (WHERE is_priced) priced, count(*) FILTER (WHERE NOT is_priced) unpriced
      FROM priced GROUP BY key, currency ORDER BY key LIMIT 200
    """
            ),
            p,
        )
        .mappings()
        .all()
    )
    result: dict[str, dict[str, Any]] = {}
    filter_field = {
        "model": "model",
        "service": "service",
        "session": "session_id",
        "prompt_version": "prompt_version",
        "environment": "environment",
    }[group_by]
    for row in rows:
        item = result.setdefault(
            row["key"],
            {
                "key": row["key"],
                "request_count": row["request_count"],
                "tokens": {
                    "input": row["input_tokens"],
                    "cached_input": row["cached_input_tokens"],
                    "output": row["output_tokens"],
                    "total": (row["input_tokens"] or 0) + (row["output_tokens"] or 0)
                    if row["input_tokens"] is not None or row["output_tokens"] is not None
                    else None,
                },
                "cost": {
                    "by_currency": [],
                    "priced_span_count": 0,
                    "unpriced_span_count": 0,
                    "partial": False,
                },
                "trace_filter": (
                    {
                        "provider": row["key"].split("/", 1)[0],
                        "model": row["key"].split("/", 1)[1],
                    }
                    if group_by == "model"
                    else {filter_field: row["key"]}
                ),
            },
        )
        if row["currency"]:
            item["cost"]["by_currency"].append(
                {"currency": row["currency"], "amount": format(row["amount"] or Decimal(0), "f")}
            )
        item["cost"]["priced_span_count"] += row["priced"]
        item["cost"]["unpriced_span_count"] += row["unpriced"]
        item["cost"]["partial"] = item["cost"]["unpriced_span_count"] > 0
    return list(result.values())


@router.get("/timeseries", operation_id="analytics_timeseries")
def timeseries(
    metric: str = Query(..., pattern="^(requests|errors|error_rate|latency_p95|tokens|cost)$"),
    bucket: str = Query(..., pattern="^(hour|day)$"),
    environment: str | None = Query(None, max_length=32),
    service: str | None = Query(None, max_length=64),
    start_from: datetime | None = None,
    start_to: datetime | None = None,
    db: Session = Depends(get_db),
    project_id: UUID = Depends(require_project),
    _permission=Depends(require("project:read")),
):
    p = _params(db, project_id, environment, service, start_from, start_to)
    now = datetime.now(UTC)
    step = timedelta(hours=1) if bucket == "hour" else timedelta(days=1)
    hi = p["start_to"] or now
    lo = p["start_from"] or hi - step * (24 if bucket == "hour" else 30)
    anchor = (
        lo.replace(minute=0, second=0, microsecond=0)
        if bucket == "hour"
        else lo.replace(hour=0, minute=0, second=0, microsecond=0)
    )
    n = int((hi - anchor + step - timedelta(microseconds=1)) // step)
    if n > 500:
        raise ApiError(422, "bucket_limit", "Requested range exceeds 500 buckets.")
    if n < 0:
        raise ApiError(422, "invalid_request", "start_from must be earlier than start_to.")
    p.update(start_from=anchor, start_to=hi)
    rows = (
        db.execute(
            text(f"""
      SELECT date_trunc('{bucket}', started_at) AS at, count(*) requests,
       count(*) FILTER (WHERE status='error') errors,
       percentile_cont(0.95) WITHIN GROUP (ORDER BY duration_ms) p95
      FROM traces t WHERE {_trace_where()} GROUP BY at ORDER BY at
    """),
            p,
        )
        .mappings()
        .all()
    )
    values = {row["at"]: row for row in rows}
    detail = {}
    if metric == "tokens":
        detail = {
            row["at"]: row
            for row in db.execute(
                text(
                    _COST_CTE
                    + f"""SELECT date_trunc('{bucket}', root_started_at) AS at,
                    sum(input_tokens) input_tokens, sum(output_tokens) output_tokens,
                    count(*) FILTER
                     (WHERE input_tokens IS NOT NULL OR output_tokens IS NOT NULL) seen
                    FROM priced GROUP BY at"""
                ),
                p,
            )
            .mappings()
            .all()
        }
    elif metric == "cost":
        detail = {
            row["at"]: row
            for row in db.execute(
                text(
                    _COST_CTE
                    + f"""SELECT date_trunc('{bucket}', root_started_at) AS at,
                    sum(amount) amount, min(currency) currency, count(DISTINCT currency) currencies,
                    count(*) FILTER (WHERE is_priced) priced,
                    count(*) FILTER (WHERE NOT is_priced) unpriced
                    FROM priced GROUP BY at"""
                ),
                p,
            )
            .mappings()
            .all()
        }
    result = []
    for i in range(n):
        at = anchor + i * step
        row = values.get(at)
        req = row["requests"] if row else 0
        err = row["errors"] if row else 0
        value = {
            "requests": req,
            "errors": err,
            "error_rate": err / req if req else None,
            "latency_p95": row["p95"] if row else None,
            "tokens": (
                (detail[at]["input_tokens"] or 0) + (detail[at]["output_tokens"] or 0)
                if metric == "tokens" and at in detail and detail[at]["seen"]
                else None
            ),
            "cost": (
                format(detail[at]["amount"] or Decimal(0), "f")
                if metric == "cost"
                and at in detail
                and detail[at]["priced"] > 0
                and detail[at]["currencies"] == 1
                else None
            ),
        }[metric]
        # Same rule as the overview total: unpriced spans make a cost partial, they do not hide it.
        partial = metric == "cost" and at in detail and detail[at]["unpriced"] > 0
        result.append({"at": at, "value": value, "partial": partial})
    return {"metric": metric, "bucket": bucket, "items": result}
