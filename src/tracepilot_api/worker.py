"""Celery worker. On Windows use ``--pool=solo`` (or threads); Docker uses prefork."""

from celery import Celery
from celery.signals import worker_ready

from tracepilot_api.config import get_settings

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
    from tracepilot_api.jobs import execute_item as run

    return run(item_id)


@worker_ready.connect
def recover_on_start(**_kwargs):
    from tracepilot_api.jobs import recover_stalled

    recover_stalled()
