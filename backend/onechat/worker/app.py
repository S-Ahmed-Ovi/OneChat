"""Celery worker. Run:  celery -A onechat.worker.app worker -B --concurrency 2 -Q default,ingest

Each worker process owns one event loop and one AppContext (database pools, Redis, OpenSearch, HTTP client),
created on first use, so async services run unchanged inside synchronous Celery tasks.
"""
from __future__ import annotations

import asyncio
import logging

from celery import Celery
from celery.schedules import crontab
from celery.signals import worker_process_shutdown

from ..core.config import get_settings
from ..core.logging import configure_logging
from .registry import NO_AUTO_RETRY, TASKS, TIME_LIMITS

settings = get_settings()
configure_logging(settings)
log = logging.getLogger("onechat.worker")

celery_app = Celery("onechat", broker=settings.celery_broker_url)
celery_app.conf.update(
    task_default_queue="default",
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    worker_prefetch_multiplier=1,
    task_time_limit=600,
    task_soft_time_limit=540,
    worker_max_tasks_per_child=50,
    broker_connection_retry_on_startup=True,
    beat_schedule={
        "subscription-sweep": {"task": "onechat.subscription_sweep", "schedule": crontab(hour=0, minute=17)},
        "crawl-due": {"task": "onechat.crawl_due", "schedule": 600.0},
        "ingest-sweep": {"task": "onechat.ingest_sweep", "schedule": 900.0},
        "cache-metrics-flush": {"task": "onechat.cache_metrics_flush", "schedule": 3600.0},
    },
)

_loop: asyncio.AbstractEventLoop | None = None
_ctx = None


def _run(name: str, **kwargs):
    global _loop, _ctx
    if _loop is None:
        _loop = asyncio.new_event_loop()
    if _ctx is None:
        from ..services.context import build_context
        from .dispatch import make_enqueue
        _ctx = _loop.run_until_complete(build_context(settings))
        _ctx.enqueue = make_enqueue(_ctx)
    return _loop.run_until_complete(TASKS[name](_ctx, **kwargs))


def _register(name: str):
    limit = TIME_LIMITS.get(name, 600)

    @celery_app.task(name=f"onechat.{name}", bind=True, max_retries=3, default_retry_delay=30,
                     time_limit=limit, soft_time_limit=int(limit * 0.9))
    def task(self, **kwargs):
        from ..ingest.pipeline import TransientError
        try:
            return _run(name, **kwargs)
        except TransientError as exc:
            # back-off 30 s, 2 min, 8 min; the pipeline marks the document failed on its last attempt
            attempt = self.request.retries + 2
            raise self.retry(exc=exc, countdown=30 * 4 ** self.request.retries, kwargs={**kwargs, "attempt": attempt}) from None
        except Exception as exc:
            log.exception("task failed", extra={"job_id": kwargs.get("job_id")})
            if name in NO_AUTO_RETRY:
                raise  # the job row records the failure; retries are manual (re-index / re-crawl / retry provisioning)
            raise self.retry(exc=exc) from None
    return task


for _name in TASKS:
    _register(_name)


@worker_process_shutdown.connect
def _shutdown(**_):
    if _ctx is not None and _loop is not None:
        from ..services.context import close_context
        _loop.run_until_complete(close_context(_ctx))
