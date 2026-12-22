"""Bounded project retention cleanup, shared by scheduler and local CLI."""

from __future__ import annotations

import argparse
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, or_, select
from sqlalchemy.orm import Session

from tracepilot_api.config import get_settings
from tracepilot_api.models import (
    AuditEvent,
    EvaluationRun,
    Project,
    ProjectRetention,
    RunItem,
    RunResult,
    Trace,
    TraceSnapshot,
)
from tracepilot_api.services.identity import record_audit


def delete_expired(
    db: Session, now: datetime | None = None, batch_size: int = 100
) -> dict[str, int]:
    """Delete no more than batch_size records per category and emit one redacted audit event."""
    now = (now or datetime.now(UTC)).astimezone(UTC)
    if not 1 <= batch_size <= 10000:
        raise ValueError("batch_size must be in 1..10000")
    counts = {"traces": 0, "snapshots": 0, "run_results": 0, "audit_events": 0}
    projects = db.scalars(select(Project)).all()
    for project in projects:
        retention = db.get(ProjectRetention, project.id)
        trace_days = retention.traces_days if retention and retention.traces_days else 30
        snapshot_days = retention.snapshots_days if retention and retention.snapshots_days else 7
        run_days = retention.run_results_days if retention and retention.run_results_days else 90
        audit_days = retention.audit_days if retention and retention.audit_days else 365
        trace_ids = db.scalars(
            select(Trace.trace_id)
            .where(
                Trace.project_id == project.id, Trace.ended_at < now - timedelta(days=trace_days)
            )
            .order_by(Trace.ended_at)
            .limit(batch_size)
        ).all()
        if trace_ids:
            counts["traces"] += (
                getattr(
                    db.execute(
                        delete(Trace).where(
                            Trace.project_id == project.id, Trace.trace_id.in_(trace_ids)
                        )
                    ),
                    "rowcount",
                    0,
                )
                or 0
            )
        snapshot_ids = db.scalars(
            select(TraceSnapshot.id)
            .where(
                TraceSnapshot.project_id == project.id,
                or_(
                    TraceSnapshot.expires_at <= now,
                    TraceSnapshot.created_at < now - timedelta(days=snapshot_days),
                ),
            )
            .order_by(TraceSnapshot.expires_at)
            .limit(batch_size)
        ).all()
        if snapshot_ids:
            counts["snapshots"] += (
                getattr(
                    db.execute(delete(TraceSnapshot).where(TraceSnapshot.id.in_(snapshot_ids))),
                    "rowcount",
                    0,
                )
                or 0
            )
        old_runs = select(EvaluationRun.id).where(
            EvaluationRun.project_id == project.id,
            EvaluationRun.created_at < now - timedelta(days=run_days),
        )
        old_item_ids = select(RunItem.id).where(
            RunItem.project_id == project.id, RunItem.run_id.in_(old_runs)
        )
        result_ids = db.scalars(
            select(RunResult.id)
            .where(RunResult.project_id == project.id, RunResult.run_item_id.in_(old_item_ids))
            .limit(batch_size)
        ).all()
        if result_ids:
            counts["run_results"] += (
                getattr(
                    db.execute(delete(RunResult).where(RunResult.id.in_(result_ids))),
                    "rowcount",
                    0,
                )
                or 0
            )
        # The maintenance audit event itself is retained for this execution.
        audit_ids = db.scalars(
            select(AuditEvent.id)
            .where(
                AuditEvent.project_id == project.id,
                AuditEvent.created_at < now - timedelta(days=audit_days),
            )
            .order_by(AuditEvent.created_at)
            .limit(batch_size)
        ).all()
        if audit_ids:
            counts["audit_events"] += (
                getattr(
                    db.execute(delete(AuditEvent).where(AuditEvent.id.in_(audit_ids))),
                    "rowcount",
                    0,
                )
                or 0
            )
        record_audit(
            db,
            organization_id=project.organization_id,
            project_id=project.id,
            action="retention.cleaned",
            target_type="retention",
            target_id=str(project.id),
            metadata=counts,
        )
    db.flush()
    return counts


def run() -> dict[str, int]:
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    engine = create_engine(get_settings().effective_database_url, pool_pre_ping=True)
    with sessionmaker(engine)() as db:
        counts = delete_expired(db)
        db.commit()
        return counts


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["run"])
    parser.parse_args(argv)
    print(run())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
