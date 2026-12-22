"""Celery worker. On Windows use ``--pool=solo`` (or threads); Docker uses prefork."""

import logging

from celery import Celery
from celery.signals import worker_ready

from tracepilot_api.config import get_settings

log = logging.getLogger("tracepilot.worker")

settings = get_settings()
celery_app = Celery("tracepilot", broker=settings.redis_url, backend=None)
celery_app.conf.update(
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    worker_prefetch_multiplier=1,
    task_ignore_result=True,
)


@celery_app.task(name="tracepilot.execute_item", acks_late=True, reject_on_worker_lost=True)
def execute_item(item_id: str):
    if settings.tracepilot_mode == "demo":
        log.info("skipping queued evaluation item while demo mode is read-only")
        return {"skipped": True, "reason": "demo_read_only"}
    from redis import Redis

    from tracepilot_api.jobs import execute_item as run

    try:
        outcome = run(item_id)
        status = (
            "retried"
            if outcome.get("retry")
            else "skipped"
            if outcome.get("skipped")
            else "failed"
            if outcome.get("failed")
            else "succeeded"
        )
    except Exception:
        status = "failed"
        raise
    finally:
        # Redis counters are durable across API and worker processes.
        try:
            Redis.from_url(settings.redis_url, socket_timeout=0.5).incr(
                f"tracepilot:metrics:jobs:evaluation_item:{status}"
            )
        except Exception:
            log.debug("Could not persist job metrics counter")
    return outcome


@worker_ready.connect
def recover_on_start(**_kwargs):
    if settings.tracepilot_mode == "demo":
        return
    from tracepilot_api.jobs import recover_stalled

    recover_stalled()
