"""Website sources: create/update/delete, crawl runs, scheduling. Crawled pages become documents (source_type web)
and go through the same ingest pipeline as uploads."""
from __future__ import annotations

import hashlib
import logging
import uuid
from datetime import UTC, datetime, timedelta

from ..core.errors import Conflict, NotFound, ValidationFailed
from ..core.ids import uuid7
from ..db import queries_ingest as I
from ..db import queries_rag as R
from ..db.engine import jdump
from ..ingest import crawler as C
from . import audit
from .audit import Actor

log = logging.getLogger("onechat.crawl")
MIN_INTERVAL_S = 3600


def _ws_out(row: dict) -> dict:
    return {k: (str(v) if isinstance(v, uuid.UUID) else v) for k, v in row.items()}


def _patterns(values: list[str] | None) -> list[str]:
    out = []
    for v in values or []:
        v = v.strip()
        if not v:
            continue
        if len(v) > 200 or not v.startswith("/"):
            raise ValidationFailed("Patterns are URL paths starting with /, for example /blog/*.", details={"field": "patterns"})
        out.append(v)
    return out[:50]


async def create_source(ctx, tenant_id, data: dict, actor: Actor, *, resolver=None) -> dict:
    tid = uuid.UUID(str(tenant_id))
    try:
        url, host = C.validate_url(data.get("root_url") or "")
    except C.CrawlError as exc:
        raise ValidationFailed(exc.message, details={"field": "root_url"}) from None
    fetcher = C.SafeFetcher(user_agent=ctx.settings.crawler_user_agent, resolver=resolver or C.system_resolver)
    try:
        await fetcher._pinned_ip(host, 443)
    except C.CrawlError as exc:
        raise ValidationFailed(exc.message, details={"field": "root_url"}) from None
    finally:
        await fetcher.close()
    async with ctx.db.tenant(tid) as tx:
        limits = await tx.one(I.PLAN_LIMITS_APP)
        existing = await tx.all(I.WEB_SOURCES_LIST_APP)
        if len(existing) >= limits["max_web_sources"]:
            raise Conflict("Your plan doesn't include more website sources." if limits["max_web_sources"] else
                           "Your plan doesn't include website crawling.", code="plan_limit")
        interval = data.get("recrawl_seconds")
        if interval is not None and int(interval) < MIN_INTERVAL_S:
            raise ValidationFailed("Re-crawl at most once an hour.", details={"field": "recrawl_seconds"})
        max_pages = min(int(data.get("max_pages") or limits["max_pages_per_crawl"]), int(limits["max_pages_per_crawl"]))
        try:
            row = await tx.one(I.WEB_SOURCE_INSERT_APP, root_url=url, registered_domain=C.registered_domain(host),
                               include_patterns=_patterns(data.get("include_patterns")),
                               exclude_patterns=_patterns(data.get("exclude_patterns")),
                               max_depth=max(0, min(int(data.get("max_depth", 3)), 10)), max_pages=max(1, max_pages),
                               recrawl_seconds=int(interval) if interval else None)
        except Exception as exc:
            if "web_sources_tenant_id_root_url_key" in str(exc) or "unique" in str(exc).lower():
                raise Conflict("This website is already a source.", code="duplicate_source") from None
            raise
        await audit.tenant_event(tx, actor, "web_source.created", target_type="web_source", target_id=str(row["id"]),
                                 after={"root_url": url})
    return _ws_out(row)


async def update_source(ctx, tenant_id, source_id: uuid.UUID, data: dict, actor: Actor) -> dict:
    tid = uuid.UUID(str(tenant_id))
    async with ctx.db.tenant(tid) as tx:
        cur = await tx.one(I.WEB_SOURCE_GET_APP, id=source_id)
        if cur is None:
            raise NotFound("Website source not found.")
        limits = await tx.one(I.PLAN_LIMITS_APP)
        interval = data.get("recrawl_seconds", cur["recrawl_seconds"])
        if interval is not None and int(interval) < MIN_INTERVAL_S:
            raise ValidationFailed("Re-crawl at most once an hour.", details={"field": "recrawl_seconds"})
        row = await tx.one(I.WEB_SOURCE_UPDATE_APP, id=source_id,
                           include_patterns=_patterns(data.get("include_patterns", cur["include_patterns"])),
                           exclude_patterns=_patterns(data.get("exclude_patterns", cur["exclude_patterns"])),
                           max_depth=max(0, min(int(data.get("max_depth", cur["max_depth"])), 10)),
                           max_pages=max(1, min(int(data.get("max_pages", cur["max_pages"])), int(limits["max_pages_per_crawl"]) or 1)),
                           recrawl_seconds=int(interval) if interval else None,
                           is_enabled=bool(data.get("is_enabled", cur["is_enabled"])))
        await audit.tenant_event(tx, actor, "web_source.updated", target_type="web_source", target_id=str(source_id))
    return _ws_out(row)


async def delete_source(ctx, tenant_id, source_id: uuid.UUID, actor: Actor) -> int:
    """Removes the source and every page document it created."""
    from . import documents
    tid = uuid.UUID(str(tenant_id))
    async with ctx.db.tenant(tid) as tx:
        if await tx.one(I.WEB_SOURCE_GET_APP, id=source_id) is None:
            raise NotFound("Website source not found.")
        pages = await tx.all(I.WEB_PAGES_FOR_SOURCE_APP, web_source_id=source_id)
    removed = 0
    for p in pages:
        if p["document_id"]:
            try:
                await documents.delete(ctx, tid, p["document_id"], actor)
                removed += 1
            except NotFound:
                pass
    async with ctx.db.tenant(tid) as tx:
        await tx.one(I.WEB_SOURCE_DELETE_APP, id=source_id)
        await audit.tenant_event(tx, actor, "web_source.deleted", target_type="web_source", target_id=str(source_id),
                                 after={"documents_removed": removed})
    return removed


async def request_crawl(ctx, tenant_id, source_id: uuid.UUID, actor: Actor) -> dict:
    tid = uuid.UUID(str(tenant_id))
    job_id = uuid7()
    async with ctx.db.tenant(tid) as tx:
        src = await tx.one(I.WEB_SOURCE_GET_APP, id=source_id)
        if src is None:
            raise NotFound("Website source not found.")
        if await tx.one(I.JOB_ACTIVE_KIND_APP, kind="crawl"):
            raise Conflict("A crawl is already running for this workspace.", code="in_progress")
        await tx.run(I.JOB_INSERT_APP, id=job_id, document_id=None, kind="crawl", params=jdump({"web_source_id": str(source_id)}))
        await audit.tenant_event(tx, actor, "web_source.crawl_requested", target_type="web_source", target_id=str(source_id))
    ctx.enqueue("crawl_source", _queue="crawl", tenant_id=str(tid), source_id=str(source_id), job_id=str(job_id))
    return {"job_id": str(job_id)}


# ------------------------------------------------------------------------------------------- worker side
async def crawl_source(ctx, tenant_id: str, source_id: str, job_id: str | None = None, *, resolver=None, transport=None,
                       sleep=None) -> dict:
    from ..ingest.pipeline import TransientError, ingest_document
    from . import documents
    tid, sid = uuid.UUID(tenant_id), uuid.UUID(source_id)
    jid = uuid.UUID(job_id) if job_id else None

    async def job(status: str, stage: str | None, progress: int, code=None, detail=None) -> None:
        if jid:
            async with ctx.db.tenant(tid) as tx:
                await tx.run(I.JOB_UPDATE_APP, id=jid, status=status, stage=stage, progress=progress, error_code=code,
                             error_detail=detail)

    async with ctx.db.tenant(tid) as tx:
        src = await tx.one(I.WEB_SOURCE_GET_APP, id=sid)
        limits = await tx.one(I.PLAN_LIMITS_APP)
        pages = {p["url"]: p for p in await tx.all(I.WEB_PAGES_FOR_SOURCE_APP, web_source_id=sid)} if src else {}
    if src is None:
        await job("cancelled", None, 0, detail="The source was deleted.")
        return {"status": "cancelled"}
    await job("running", "fetching", 5)
    async with ctx.db.tenant(tid) as tx:
        keys = {p["url"]: (await tx.one(I.DOCUMENT_GET_APP, id=p["document_id"]) or {}).get("storage_key")
                for p in pages.values() if p["document_id"]}

    def loader(key: str | None):
        def load() -> str | None:
            if not key or not key.endswith(".html"):
                return None
            with ctx.storage.open(tid, key) as fh:
                return fh.read(C.MAX_HTML_BYTES).decode("utf-8", errors="replace")
        return load

    known = {u: {"etag": p["etag"], "last_modified": p["last_modified"],
                 "text_hash": bytes(p["text_hash"]) if p["text_hash"] else None, "load": loader(keys.get(u))}
             for u, p in pages.items()}
    fetcher = C.SafeFetcher(user_agent=ctx.settings.crawler_user_agent, resolver=resolver or C.system_resolver, transport=transport)
    try:
        kw = {"sleep": sleep} if sleep else {}
        res = await C.crawl(fetcher, root_url=src["root_url"], max_depth=int(src["max_depth"]),
                            max_pages=min(int(src["max_pages"]), int(limits["max_pages_per_crawl"]) or 1),
                            include=list(src["include_patterns"]), exclude=list(src["exclude_patterns"]), known=known, **kw)
    except C.CrawlError as exc:
        res = C.CrawlResult(error=exc.message)
    finally:
        await fetcher.close()

    indexed = 0
    problems: list[str] = []
    await job("running", "indexing", 50)
    for n, page in enumerate(res.changed, 1):
        url = page["url"]
        doc_id = C.page_doc_id(sid, url)
        ext = "pdf" if page["kind"] == "pdf" else "txt" if page["kind"] == "txt" else "html"
        key = ctx.storage.key(tid, "uploads", f"web-{doc_id}.{ext}")
        body: bytes = page["body"]
        sha = hashlib.sha256(body).digest()
        async with ctx.db.tenant(tid) as tx:
            dup = await tx.one(R.DOCUMENT_BY_SHA_APP, sha256=sha)
            if dup and dup["id"] != doc_id:
                problems.append(f"{url}: same content as another page")
                continue
        ctx.storage.write(tid, key, iter([body]), len(body) + 1)
        async with ctx.db.tenant(tid) as tx:
            existing = await tx.one(I.DOCUMENT_GET_APP, id=doc_id)
            title = (page["title"] or url)[:300]
            if existing:
                await tx.run(I.DOCUMENT_REPLACE_FILE_APP, id=doc_id, storage_key=key, size_bytes=len(body), sha256=sha,
                             title=title, detected_type=page["kind"])
            else:
                await tx.run(I.DOCUMENT_INSERT_QUEUED_APP, id=doc_id, title=title, source_type="web", web_source_id=sid,
                             original_filename=url, detected_type=page["kind"], size_bytes=len(body), sha256=sha,
                             storage_key=key, created_by=None)
        try:
            out = await ingest_document(ctx, str(tid), str(doc_id))
        except TransientError:
            problems.append(f"{url}: embedding service unavailable, will retry on the next crawl")
            continue
        ok = out.get("status") == "ready"
        indexed += ok
        if not ok:
            problems.append(f"{url}: {out.get('code')}")
        async with ctx.db.tenant(tid) as tx:
            await tx.run(I.WEB_PAGE_UPSERT_APP, web_source_id=sid, url=url, content_hash=sha,
                         text_hash=page["text_hash"] if ok else None, document_id=doc_id, http_status=200, etag=page["etag"],
                         last_modified=page["last_modified"], changed=True)
        await job("running", "indexing", 50 + int(45 * n / max(1, len(res.changed))))
    async with ctx.db.tenant(tid) as tx:
        for url in res.unchanged:
            p = pages.get(url)
            if p:
                await tx.run(I.WEB_PAGE_UPSERT_APP, web_source_id=sid, url=url, content_hash=p["content_hash"],
                             text_hash=p["text_hash"], document_id=p["document_id"], http_status=p["http_status"] or 200,
                             etag=p["etag"], last_modified=p["last_modified"], changed=False)
    for url in res.gone:
        p = pages.get(url)
        if p and p["document_id"]:
            try:
                await documents.delete(ctx, tid, p["document_id"], audit.SYSTEM)
            except NotFound:
                pass
        if p:
            async with ctx.db.tenant(tid) as tx:
                await tx.run(I.WEB_PAGE_DELETE_APP, id=p["id"])
    status = "failed" if res.error else ("partial" if problems else "ok")
    detail = res.error or ("; ".join(problems[:10]) if problems else None)
    async with ctx.db.tenant(tid) as tx:
        await tx.run(I.WEB_SOURCE_FINISHED_APP, id=sid, status=status, error=detail, pages_seen=res.pages_seen,
                     pages_indexed=indexed + len(res.unchanged))
        await audit.tenant_event(tx, audit.SYSTEM, "web_source.crawled", target_type="web_source", target_id=str(sid),
                                 after={"status": status, "changed": len(res.changed), "unchanged": len(res.unchanged),
                                        "gone": len(res.gone), "skipped": len(res.skipped)})
    await job("failed" if res.error else "succeeded", "done", 100, code="crawl_failed" if res.error else None, detail=detail)
    return {"status": status, "changed": len(res.changed), "indexed": indexed, "unchanged": len(res.unchanged),
            "gone": len(res.gone), "skipped": res.skipped, "error": res.error}


async def crawl_due(ctx) -> dict:
    """Beat task: claim sources whose next crawl is due and queue them (claimed for 2 h against double runs)."""
    async with ctx.db.platform() as tx:
        rows = await tx.all(I.CRAWL_CLAIM_DUE, limit=20)
    for r in rows:
        ctx.enqueue("crawl_source", _queue="crawl", tenant_id=str(r["tenant_id"]), source_id=str(r["id"]))
    return {"queued": len(rows)}


async def ingest_sweep(ctx, *, older_than_min: int = 30) -> dict:
    """Beat task: documents stuck in a non-final state (lost task, worker restart) are queued again."""
    before = datetime.now(UTC) - timedelta(minutes=older_than_min)
    async with ctx.db.platform() as tx:
        tenants = await tx.all(I.TENANTS_STALE_INGEST, before=before)
    n = 0
    for t in tenants:
        async with ctx.db.tenant(t["tenant_id"]) as tx:
            stale = await tx.all(I.DOCUMENTS_STALE_APP, before=before)
        for d in stale:
            ctx.enqueue("ingest_document", _queue="ocr" if d["detected_type"] in ("png", "jpg", "tiff") else "ingest",
                        tenant_id=str(t["tenant_id"]), document_id=str(d["id"]))
            n += 1
    return {"requeued": n}
