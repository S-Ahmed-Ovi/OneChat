"""Liveness, readiness and public legal text."""
from __future__ import annotations

import asyncio
import hmac

from fastapi import APIRouter, Depends, Header
from fastapi.responses import JSONResponse, PlainTextResponse

from ... import __version__
from ...core import metrics
from ...core.errors import NotFound
from ...db import queries as Q
from ...db import queries_platform as P
from ...services.context import AppContext
from ..deps import get_ctx

router = APIRouter(tags=["system"])


@router.get("/healthz")
async def healthz():
    """Liveness: the process answers."""
    return {"status": "ok", "version": __version__}


async def component_status(ctx: AppContext) -> dict[str, dict]:
    async def check(name, coro):
        try:
            await asyncio.wait_for(coro, timeout=3)
            return name, {"ok": True}
        except Exception as exc:
            return name, {"ok": False, "error": type(exc).__name__}

    async def db():
        async with ctx.db.tenant("00000000-0000-0000-0000-000000000000") as tx:
            await tx.scalar(Q.HEALTH)

    async def search():
        health = await ctx.search.cluster.health()
        if health.get("status") == "red":
            raise RuntimeError("cluster red")

    results = await asyncio.gather(check("postgres", db()), check("redis", ctx.redis.ping()), check("opensearch", search()))
    return dict(results)


@router.get("/readyz")
async def readyz(ctx: AppContext = Depends(get_ctx)):
    """Readiness: Postgres, Redis and OpenSearch answer (503 with details if not)."""
    components = await component_status(ctx)
    ok = all(c["ok"] for c in components.values())
    return JSONResponse(status_code=200 if ok else 503, content={"status": "ready" if ok else "degraded", "components": components})


@router.get("/v1/legal/processing-notice", tags=["auth"])
async def processing_notice(lang: str = "en", ctx: AppContext = Depends(get_ctx)):
    """The current data-processing notice in Bangla or English."""
    async with ctx.db.platform() as tx:
        notice = await tx.one(Q.NOTICE_CURRENT)
    if not notice:
        return {"version": None, "body": ""}
    return {"version": notice["version"], "lang": "bn" if lang == "bn" else "en",
            "body": notice["body_bn"] if lang == "bn" else notice["body_en"], "published_at": notice["published_at"]}


@router.get("/v1/public/plans", tags=["public"])
async def public_plans(ctx: AppContext = Depends(get_ctx)):
    """Plans offered at sign-up, for the landing page and the sign-up form (limits and price only)."""
    async with ctx.db.platform() as tx:
        rows = await tx.all(P.PUBLIC_PLANS)
    return [dict(r) for r in rows]


@router.get("/v1/public/site", tags=["public"])
async def public_site(ctx: AppContext = Depends(get_ctx)):
    """Landing-page settings: the optional live-demo widget key (ONECHAT_DEMO_WIDGET_KEY)."""
    key = ctx.settings.demo_widget_key.strip()
    return {"demo_widget_key": key if key.startswith("oc_pk_") else None}


# Celery (Redis broker) keeps each queue as a list named after it.
CELERY_QUEUES = ("default", "ingest", "ocr", "crawl", "reindex")


def collectors(ctx: AppContext) -> list:
    async def components():
        status = await component_status(ctx)
        return [("onechat_component_up", "1 if the component answered its health check", {"component": k}, int(v["ok"]))
                for k, v in status.items()]

    async def queues():
        rows = []
        for q in CELERY_QUEUES:
            rows.append(("onechat_queue_depth", "Jobs waiting in each worker queue", {"queue": q}, await ctx.redis.llen(q)))
        return rows

    async def jobs():
        async with ctx.db.platform() as tx:
            recent = await tx.all(P.JOBS_RECENT_COUNTS)
            stuck = await tx.scalar(P.JOBS_STUCK)
        rows = [("onechat_jobs_24h", "Ingestion, crawl and re-index jobs in the last 24 h by status",
                 {"kind": r["kind"], "status": r["status"]}, int(r["n"])) for r in recent]
        rows.append(("onechat_jobs_stuck", "Jobs running for more than 2 hours", {}, int(stuck or 0)))
        return rows

    return [components, queues, jobs]


@router.get("/metrics", include_in_schema=False)
async def prometheus_metrics(ctx: AppContext = Depends(get_ctx), authorization: str | None = Header(default=None)):
    """Prometheus text format. Not routed by Caddy (internal network only); if ONECHAT_METRICS_TOKEN is set, a
    matching bearer token is also required."""
    token = ctx.settings.metrics_token
    if token and not hmac.compare_digest((authorization or "").removeprefix("Bearer ").strip(), token):
        raise NotFound()
    body = await metrics.REGISTRY.render(collectors(ctx), redis=ctx.redis)
    return PlainTextResponse(body, media_type="text/plain; version=0.0.4; charset=utf-8")
