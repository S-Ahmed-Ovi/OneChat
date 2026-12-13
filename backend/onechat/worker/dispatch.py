"""How the API hands work to the worker.

Normal mode: send the task to Celery by name (the API never imports the worker app).
Eager mode (ONECHAT_TASKS_EAGER=true; tests and single-process dev): run the task in this process's event loop,
keeping the asyncio.Task in ctx.background so tests can await completion.
"""
from __future__ import annotations

import asyncio
import logging

from .registry import QUEUES, TASKS

log = logging.getLogger("onechat.dispatch")


def make_enqueue(ctx):
    if ctx.settings.tasks_eager:
        def enqueue(name: str, _queue: str | None = None, **kwargs) -> None:
            if name not in TASKS:
                raise KeyError(name)

            async def run():
                try:
                    await TASKS[name](ctx, **kwargs)
                except Exception:
                    log.exception("eager task failed", extra={"job_id": kwargs.get("job_id")})
            ctx.background.append(asyncio.get_running_loop().create_task(run()))
        return enqueue

    from celery import Celery
    client = Celery("onechat", broker=ctx.settings.celery_broker_url)

    def enqueue(name: str, _queue: str | None = None, **kwargs) -> None:
        if name not in TASKS:
            raise KeyError(name)
        client.send_task(f"onechat.{name}", kwargs=kwargs, queue=_queue or QUEUES.get(name, "default"))
    return enqueue


async def drain_background(ctx) -> None:
    """Await every in-process task started so far (and any they start)."""
    while ctx.background:
        tasks, ctx.background[:] = list(ctx.background), []
        await asyncio.gather(*tasks)
