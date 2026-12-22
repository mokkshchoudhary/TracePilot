"""Bounded-cardinality Prometheus instrumentation for the API process."""

import logging
import time
from typing import Any, cast

from prometheus_client import CollectorRegistry, Counter, Gauge, Histogram, generate_latest
from prometheus_client.core import GaugeMetricFamily

REGISTRY = CollectorRegistry()
log = logging.getLogger("tracepilot.metrics")
HTTP_REQUESTS = Counter(
    "tracepilot_http_requests_total",
    "HTTP requests",
    ("method", "route", "status_class"),
    registry=REGISTRY,
)
HTTP_DURATION = Histogram(
    "tracepilot_http_request_duration_seconds",
    "HTTP request duration",
    ("method", "route"),
    registry=REGISTRY,
)
INGEST_TRACES = Counter(
    "tracepilot_ingest_traces_total",
    "Trace ingestion outcomes",
    ("endpoint", "result"),
    registry=REGISTRY,
)
INGEST_SPANS = Counter(
    "tracepilot_ingest_spans_total", "Ingested spans", ("endpoint",), registry=REGISTRY
)
INGEST_DURATION = Histogram(
    "tracepilot_ingest_duration_seconds", "Ingestion duration", ("endpoint",), registry=REGISTRY
)
DROPPED = Counter(
    "tracepilot_dropped_events_total", "Dropped events", ("reason",), registry=REGISTRY
)
QUEUE_DEPTH = Gauge("tracepilot_queue_depth", "Celery queue length", ("queue",), registry=REGISTRY)
WORKER_UP = Gauge("tracepilot_worker_up", "Celery worker reachability", registry=REGISTRY)
SCHEDULER_LAST_RUN = Gauge(
    "tracepilot_scheduler_last_run_timestamp_seconds", "Last scheduler tick", registry=REGISTRY
)
OPEN_INCIDENTS = Gauge("tracepilot_open_incidents", "Open incidents", registry=REGISTRY)


class DurableJobsCollector:
    def collect(self):
        family = GaugeMetricFamily(
            "tracepilot_jobs_total", "Durable job completion counts", labels=["kind", "status"]
        )
        try:
            from redis import Redis

            from tracepilot_api.config import get_settings

            client = Redis.from_url(get_settings().redis_url, socket_timeout=0.5)
            for kind in ("evaluation_item", "webhook", "retention", "otlp_finalize"):
                for status in ("succeeded", "failed", "retried", "skipped"):
                    value = client.get(f"tracepilot:metrics:jobs:{kind}:{status}")
                    family.add_metric([kind, status], int(value or 0))
            client.close()
        except Exception:
            log.debug("Could not read durable job counters")
        yield family


REGISTRY.register(DurableJobsCollector())


def scrape(db_factory, settings):
    """Refresh scrape-time values; unavailable optional services retain prior values."""
    if settings.redis_url:
        try:
            from redis import Redis

            client = Redis.from_url(settings.redis_url, socket_timeout=0.5)
            QUEUE_DEPTH.labels("celery").set(client.llen("celery"))
            # Cache worker pings for at most 30 seconds.
            now = time.monotonic()
            cached_at = getattr(scrape, "_ping_at", 0)
            if now - cached_at > 30:
                # A throwaway client bound to the current settings; importing the worker
                # module here would pin its broker URL for the whole process.
                from celery import Celery

                probe = Celery("tracepilot-metrics-probe", broker=settings.redis_url)
                try:
                    replies = probe.control.inspect(timeout=0.5).ping() or {}
                finally:
                    probe.close()
                WORKER_UP.set(1 if replies else 0)
                cast(Any, scrape)._ping_at = now
            client.close()
        except Exception:
            log.debug("Could not refresh Redis scrape metrics")
    try:
        from sqlalchemy import func, select

        from tracepilot_api.models import Incident, SchedulerState

        with db_factory() as db:
            OPEN_INCIDENTS.set(
                db.scalar(
                    select(func.count()).select_from(Incident).where(Incident.status == "open")
                )
                or 0
            )
            state = db.get(SchedulerState, "leader")
            if state and state.value.get("last_tick"):
                from datetime import datetime

                SCHEDULER_LAST_RUN.set(datetime.fromisoformat(state.value["last_tick"]).timestamp())
    except Exception:
        log.debug("Could not refresh database scrape metrics")
    return generate_latest(REGISTRY)
