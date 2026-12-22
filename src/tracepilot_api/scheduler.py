"""Leader-elected alert scheduler and periodic housekeeping process."""

import logging
import time
from collections.abc import Callable
from datetime import UTC, datetime

from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from tracepilot_api.config import get_settings
from tracepilot_api.models import SchedulerState
from tracepilot_api.retention import delete_expired
from tracepilot_api.services.alerts import evaluate_once as evaluate_rules
from tracepilot_api.services.alerts import prune_evaluations
from tracepilot_api.services.webhooks import deliver_pending

log = logging.getLogger("tracepilot.scheduler")
HOUSEKEEPING: list[Callable] = []
LOCK_ID = 734221706


def register_housekeeping(job: Callable) -> Callable:
    if job not in HOUSEKEEPING:
        HOUSEKEEPING.append(job)
    return job


register_housekeeping(delete_expired)


def _builtin_jobs(db, now: datetime) -> None:
    from tracepilot_api.routes.ingest_extensions import finalize_staged

    finalize_staged(db, max_traces=100)
    prune_evaluations(db, now)


class Scheduler:
    def __init__(self, factory=None, settings=None):
        self.settings = settings or get_settings()
        if factory is None:
            engine = create_engine(self.settings.effective_database_url, pool_pre_ping=True)
            factory = sessionmaker(engine, expire_on_commit=False)
        self.factory = factory

    def acquire_lock(self, connection) -> bool:
        return bool(
            connection.execute(
                text("SELECT pg_try_advisory_lock(:lock_id)"), {"lock_id": LOCK_ID}
            ).scalar()
        )

    def evaluate_once(self, now: datetime | None = None) -> int:
        if self.settings.tracepilot_mode == "demo":
            return 0
        now = now or datetime.now(UTC)
        if now.tzinfo is None:
            raise ValueError("scheduler clock must be timezone-aware")
        with self.factory() as db:
            count = evaluate_rules(db, now.astimezone(UTC))
            _builtin_jobs(db, now.astimezone(UTC))
            for job in tuple(HOUSEKEEPING):
                job(db, now.astimezone(UTC))
            deliver_pending(db, self.settings, now.astimezone(UTC))
            state = db.get(SchedulerState, "leader")
            if state is None:
                db.add(
                    SchedulerState(
                        name="leader", value={"last_tick": now.astimezone(UTC).isoformat()}
                    )
                )
            else:
                state.value = {"last_tick": now.astimezone(UTC).isoformat()}
            db.commit()
            return count

    def serve(self) -> None:
        engine = create_engine(self.settings.effective_database_url, pool_pre_ping=True)
        with engine.connect() as connection:
            if not self.acquire_lock(connection):
                log.info("another scheduler owns the PostgreSQL advisory lock; staying idle")
                while True:
                    time.sleep(self.settings.scheduler_interval_seconds)
            log.info("scheduler leader lock acquired")
            try:
                while True:
                    try:
                        self.evaluate_once(datetime.now(UTC))
                    except Exception:
                        log.exception("scheduler tick failed")
                    time.sleep(self.settings.scheduler_interval_seconds)
            finally:
                connection.execute(
                    text("SELECT pg_advisory_unlock(:lock_id)"), {"lock_id": LOCK_ID}
                )
                connection.commit()


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    Scheduler().serve()


if __name__ == "__main__":
    main()
