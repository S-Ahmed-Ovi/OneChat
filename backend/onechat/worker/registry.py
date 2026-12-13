"""Task bodies (async), shared by the Celery worker and the in-process eager runner."""
from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

from ..services import subscriptions, tenants


async def provision_tenant(ctx, tenant_id: str, job_id: str | None = None) -> Any:
    return await tenants.provision(ctx, tenant_id, job_id)


async def subscription_sweep(ctx) -> Any:
    return await subscriptions.sweep(ctx)


async def ingest_document(ctx, tenant_id: str, document_id: str, job_id: str | None = None, attempt: int = 1) -> Any:
    from ..ingest.pipeline import ingest_document as run
    return await run(ctx, tenant_id, document_id, job_id, attempt)


async def reindex_tenant(ctx, tenant_id: str, job_id: str | None = None) -> Any:
    from ..services.reindex import reindex_tenant as run
    return await run(ctx, tenant_id, job_id)


async def crawl_source(ctx, tenant_id: str, source_id: str, job_id: str | None = None) -> Any:
    from ..services.crawl import crawl_source as run
    return await run(ctx, tenant_id, source_id, job_id)


async def crawl_due(ctx) -> Any:
    from ..services.crawl import crawl_due as run
    return await run(ctx)


async def ingest_sweep(ctx) -> Any:
    from ..services.crawl import ingest_sweep as run
    return await run(ctx)


async def cache_metrics_flush(ctx) -> Any:
    from ..services.cache_stats import flush
    return await flush(ctx)


TASKS: dict[str, Callable[..., Awaitable[Any]]] = {
    "cache_metrics_flush": cache_metrics_flush,
    "provision_tenant": provision_tenant,
    "subscription_sweep": subscription_sweep,
    "ingest_document": ingest_document,
    "reindex_tenant": reindex_tenant,
    "crawl_source": crawl_source,
    "crawl_due": crawl_due,
    "ingest_sweep": ingest_sweep,
}

# Default queue per task (callers may override with _queue, e.g. images go to "ocr").
QUEUES = {"ingest_document": "ingest", "reindex_tenant": "reindex", "crawl_source": "crawl"}
# Hard time limits (seconds); soft limit is 90 % of it. A 300-page scanned PDF OCRs in well under 30 minutes.
TIME_LIMITS = {"ingest_document": 1800, "reindex_tenant": 4 * 3600, "crawl_source": 3600}
# Tasks that retry on their own error type only (see worker.app); the rest record failures and stop.
NO_AUTO_RETRY = {"provision_tenant", "ingest_document", "reindex_tenant", "crawl_source"}
