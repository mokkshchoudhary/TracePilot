"""SQL-backed metric evaluation and durable incident transitions."""

from datetime import datetime, timedelta
from decimal import Decimal

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from tracepilot_api.models import (
    AlertEvaluation,
    AlertRule,
    Incident,
    Notification,
)


def metric_value(
    db: Session, rule: AlertRule, start: datetime, end: datetime
) -> tuple[Decimal | None, int]:
    """Return (metric, observations); all queries are bounded by the rolling window."""
    params = {
        "project_id": rule.project_id,
        "start": start,
        "end": end,
        "environment": rule.environment,
    }
    if rule.metric in {"error_rate", "latency_p95"}:
        row = (
            db.execute(
                text("""SELECT
          100.0 * count(*) FILTER (WHERE status='error') / NULLIF(count(*),0) AS error_rate,
          percentile_cont(0.95) WITHIN GROUP (ORDER BY duration_ms) AS latency_p95,
          count(*) AS samples FROM traces
          WHERE project_id=:project_id AND started_at>=:start AND started_at<:end
          AND (CAST(:environment AS text) IS NULL OR environment=:environment)"""),
                params,
            )
            .mappings()
            .one()
        )
        value = row[rule.metric]
        return (Decimal(str(value)) if value is not None else None, int(row["samples"]))
    if rule.metric == "repeated_tool_calls":
        row = (
            db.execute(
                text("""WITH repeats AS (
          SELECT s.trace_id FROM spans s JOIN traces t USING(project_id,trace_id)
          WHERE s.project_id=:project_id AND s.kind='tool'
            AND t.started_at>=:start AND t.started_at<:end
            AND (CAST(:environment AS text) IS NULL OR t.environment=:environment)
          GROUP BY s.trace_id,s.parent_span_id,s.name HAVING count(*)>=3
        ) SELECT count(DISTINCT trace_id) AS value,
          count(DISTINCT trace_id) AS samples FROM repeats"""),
                params,
            )
            .mappings()
            .one()
        )
        return Decimal(row["value"]), int(row["samples"])
    if rule.metric == "evaluation_quality":
        row = (
            db.execute(
                text("""SELECT avg(rr.score) AS value,count(*) AS samples FROM run_results rr
          JOIN run_items ri ON ri.id=rr.run_item_id AND ri.project_id=rr.project_id
          JOIN runs r ON r.id=ri.run_id AND r.project_id=ri.project_id
          WHERE rr.project_id=:project_id AND r.finished_at>=:start AND r.finished_at<:end
            AND rr.score IS NOT NULL AND rr.skipped=false"""),
                params,
            )
            .mappings()
            .one()
        )
        return (
            Decimal(str(row["value"])) if row["value"] is not None else None,
            int(row["samples"]),
        )
    # Keep decimal arithmetic in PostgreSQL. Unknown or incomplete prices contribute no amount;
    # their span count is included in samples so operators can see the coverage denominator.
    row = (
        db.execute(
            text("""WITH spans_in_window AS (
      SELECT s.* FROM spans s JOIN traces t USING(project_id,trace_id)
      WHERE s.project_id=:project_id AND s.kind='llm' AND t.started_at>=:start AND t.started_at<:end
        AND (CAST(:environment AS text) IS NULL OR t.environment=:environment)
    ), priced AS (
      SELECT s.input_tokens,s.output_tokens,s.cached_input_tokens,p.currency,
       CASE WHEN s.input_tokens IS NOT NULL AND s.output_tokens IS NOT NULL
         AND p.id IS NOT NULL THEN
        ((s.input_tokens-COALESCE(s.cached_input_tokens,0))*p.input_per_million
         +COALESCE(s.cached_input_tokens,0)*p.cached_input_per_million
         +s.output_tokens*p.output_per_million)/1000000 END amount
      FROM spans_in_window s LEFT JOIN LATERAL (
       SELECT mp.* FROM model_prices mp JOIN projects pr ON pr.id=:project_id
       WHERE mp.provider=s.provider AND mp.model=s.model
         AND (mp.organization_id=pr.organization_id OR mp.organization_id IS NULL)
         AND mp.effective_from<=s.started_at
         AND (mp.effective_to IS NULL OR s.started_at<mp.effective_to)
       ORDER BY (mp.organization_id IS NOT NULL) DESC LIMIT 1
      ) p ON true
    ) SELECT sum(amount) AS value,count(*) AS samples FROM priced"""),
            params,
        )
        .mappings()
        .one()
    )
    return (
        Decimal(str(row["value"])) if row["value"] is not None else Decimal(0),
        int(row["samples"]),
    )


def _notify(db: Session, rule: AlertRule, incident: Incident, event: str, now: datetime) -> None:
    incident.last_notified_at = now
    db.add(
        Notification(
            project_id=rule.project_id,
            incident_id=incident.id,
            kind="app",
            event=event,
            created_at=now,
            delivery_state="delivered",
        )
    )
    if rule.notify_webhook:
        db.add(
            Notification(
                project_id=rule.project_id,
                incident_id=incident.id,
                kind="webhook",
                event=event,
                created_at=now,
                delivery_state="pending",
                next_attempt_at=now,
            )
        )


def evaluate_rule(db: Session, rule: AlertRule, now: datetime) -> AlertEvaluation:
    # A transaction-scoped lock makes direct/concurrent evaluator calls obey the same
    # transition serialization as the single scheduler process.
    db.execute(
        text("SELECT pg_advisory_xact_lock(hashtext(:key))"),
        {"key": f"tracepilot-alert:{rule.project_id}:{rule.id}"},
    )
    db.refresh(rule)
    start = now - timedelta(minutes=rule.window_minutes)
    try:
        with db.begin_nested():
            value, samples = metric_value(db, rule, start, now)
        breached = value is not None and (
            value > rule.threshold if rule.comparator == "gt" else value < rule.threshold
        )
        outcome = (
            "insufficient_samples"
            if samples < rule.min_samples
            else (
                "muted"
                if rule.muted_until and rule.muted_until > now
                else ("breach" if breached else "ok")
            )
        )
    except Exception:
        value, samples, breached, outcome = None, 0, False, "error"
    evaluation = AlertEvaluation(
        project_id=rule.project_id,
        rule_id=rule.id,
        evaluated_at=now,
        window_start=start,
        window_end=now,
        value=value,
        samples=samples,
        breached=breached,
        outcome=outcome,
    )
    db.add(evaluation)
    if outcome in {"insufficient_samples", "muted", "error"}:
        return evaluation
    incident = db.scalar(
        select(Incident)
        .where(
            Incident.project_id == rule.project_id,
            Incident.rule_id == rule.id,
            Incident.status != "resolved",
        )
        .with_for_update()
    )
    if outcome == "breach":
        if incident:
            incident.last_value = value
            if incident.peak_value is None or (value is not None and value > incident.peak_value):
                incident.peak_value = value
            incident.breach_count += 1
        else:
            previous = db.scalar(
                select(Incident)
                .where(
                    Incident.project_id == rule.project_id,
                    Incident.rule_id == rule.id,
                    Incident.status == "resolved",
                )
                .order_by(Incident.resolved_at.desc())
                .limit(1)
            )
            in_cooldown = (
                previous
                and previous.resolved_at
                and now < previous.resolved_at + timedelta(minutes=rule.cooldown_minutes)
            )
            if not in_cooldown:
                incident = Incident(
                    project_id=rule.project_id,
                    rule_id=rule.id,
                    previous_incident_id=previous.id if previous else None,
                    status="open",
                    opened_at=now,
                    last_value=value,
                    peak_value=value,
                    breach_count=1,
                )
                db.add(incident)
                db.flush()
                _notify(db, rule, incident, "reopened" if previous else "opened", now)
    elif incident:
        incident.status = "resolved"
        incident.resolved_at = now
        incident.resolved_reason = "recovered"
        _notify(db, rule, incident, "resolved", now)
    return evaluation


def evaluate_once(db: Session, now: datetime) -> int:
    rules = db.scalars(
        select(AlertRule)
        .where(AlertRule.enabled.is_(True))
        .order_by(AlertRule.project_id, AlertRule.id)
    ).all()
    for rule in rules:
        evaluate_rule(db, rule, now)
    return len(rules)


def prune_evaluations(db: Session, now: datetime) -> int:
    result = db.execute(
        text("DELETE FROM alert_evaluations WHERE evaluated_at < :cutoff"),
        {"cutoff": now - timedelta(days=30)},
    )
    return getattr(result, "rowcount", 0) or 0
