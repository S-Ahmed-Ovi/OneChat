"""Blue/green re-index of a workspace.

Triggered when the workspace's embedding profile changes (processing policy or platform default), or by a platform
admin ("rebuild index"). Steps:
  1. Create generation N+1 with the target profile's embedding settings in its _meta. The alias still points at N,
     so answers keep working from the old index the whole time, embedded with the old model.
  2. Re-parse and re-embed every ready document from its stored original (web pages keep their HTML) into N+1.
     Uploads that finish meanwhile are written to both generations by the ingest pipeline.
  3. Catch up anything that changed since step 2 began, remove chunks of documents deleted meanwhile.
  4. Swap the alias atomically, record the new generation and its profile, bump kb_version, delete generation N.
A failure before step 4 leaves N live and untouched; the half-built N+1 is deleted and the job can be retried.
Only one re-index runs per workspace (Redis lock).
"""
from __future__ import annotations

import asyncio
import logging
import uuid
from datetime import UTC, datetime

from ..core import redis_keys
from ..db import queries_ingest as I
from ..db import queries_rag as R
from ..db.engine import jdump
from ..ingest.parsers import ParseError, parse_file
from ..rag.chunking import Chunker
from ..rag.indexer import index_chunks
from ..rag.query import Vocabulary
from ..rag.tokens import counter_for
from ..search.mapping import EmbeddingSpec
from ..search.provisioning import provision_index, swap_alias
from ..search.resolver import index_name
from . import audit

log = logging.getLogger("onechat.reindex")
LOCK_TTL_S = 4 * 3600


async def embedder_for_profile(ctx, profile_id) -> tuple:
    from .knowledge import embedder_for
    async with ctx.db.platform() as tx:
        row = await tx.one(I.PROFILE_FULL, id=uuid.UUID(str(profile_id)))
    if row is None:
        raise ValueError("embedding profile not found")
    return await embedder_for(ctx, row), row


def _spec(row: dict) -> EmbeddingSpec:
    return EmbeddingSpec(str(row["profile_id"]), row["profile_model"], int(row["profile_dimension"]),
                         query_prefix=row["query_prefix"] or "", passage_prefix=row["passage_prefix"] or "",
                         normalize=bool(row["profile_normalize"]))


async def request(ctx, tenant_id, actor) -> dict:
    """Platform action: rebuild the index (same or newly assigned profile). Returns the job id."""
    from ..core.ids import uuid7
    tid = uuid.UUID(str(tenant_id))
    async with ctx.db.platform() as tx:
        st = await tx.one(I.TENANT_REQUEST_REINDEX, id=tid)
        if st is None:
            from ..core.errors import Conflict
            raise Conflict("Only active workspaces can be re-indexed.", code="invalid_state")
        job_id = uuid7()
        from ..db import queries as Q
        await tx.run(Q.JOB_INSERT, id=job_id, tenant_id=tid, kind="reindex_tenant",
                     params=jdump({"target_generation": st["reindex_target_generation"]}))
        await audit.platform_event(tx, actor, "tenant.reindex_requested", tenant_id=str(tid), target_type="tenant",
                                   target_id=str(tid), after={"target_generation": st["reindex_target_generation"]})
    ctx.enqueue("reindex_tenant", _queue="reindex", tenant_id=str(tid), job_id=str(job_id))
    return {"job_id": str(job_id), "target_generation": st["reindex_target_generation"]}


async def _job(ctx, tid, job_id, **kw) -> None:
    if not job_id:
        return
    from ..db import queries as Q
    async with ctx.db.platform() as tx:
        await tx.run(Q.JOB_UPDATE, id=uuid.UUID(str(job_id)), status=kw.get("status", "running"), stage=kw.get("stage"),
                     progress=kw.get("progress", 0), error_code=kw.get("error_code"), error_detail=kw.get("error_detail"))


async def _index_doc(ctx, tid, target: str, doc: dict, chunker: Chunker, embedder, vocab: Vocabulary, kb: int) -> int:
    with ctx.storage.local_path(tid, doc["storage_key"]) as path:
        parsed = await asyncio.to_thread(parse_file, path, doc["detected_type"], title=doc["title"])
    if doc["source_type"] == "web":
        parsed.doc.url = doc["original_filename"]
    chunks = chunker.chunk(parsed.doc, doc_id=str(doc["id"]))
    r = await index_chunks(ctx.search, target, tenant_id=str(tid), doc_id=str(doc["id"]), doc_title=doc["title"],
                           source_type=doc["source_type"], chunks=chunks, embedder=embedder, vocab=vocab, kb_version=kb,
                           url=parsed.doc.url)
    return r.children


async def reindex_tenant(ctx, tenant_id: str, job_id: str | None = None) -> dict:
    tid = uuid.UUID(tenant_id)
    lock = redis_keys.t(tid, "lock", "reindex")
    if not await ctx.redis.set(lock, job_id or "1", nx=True, ex=LOCK_TTL_S):
        await _job(ctx, tid, job_id, status="cancelled", error_code="already_running",
                   error_detail="Another re-index is running for this workspace.")
        return {"status": "already_running"}
    target = None
    try:
        async with ctx.db.platform() as tx:
            st = await tx.one(I.TENANT_INDEX_STATE, id=tid)
        if not st or st["status"] != "active" or not st["reindex_target_generation"]:
            await _job(ctx, tid, job_id, status="cancelled", error_detail="Nothing to re-index.")
            return {"status": "nothing_to_do"}
        gen_from, gen_to = int(st["index_generation"]), int(st["reindex_target_generation"])
        embedder, prow = await embedder_for_profile(ctx, st["embedding_profile_id"])
        from dataclasses import replace

        from .knowledge import chunk_config_for
        await _job(ctx, tid, job_id, stage="creating_index", progress=2)
        await provision_index(ctx.search, tenant_id=str(tid), generation=gen_to, embedding=_spec(prow),
                              budget=replace(ctx.shard_budget, spare_for_reindex=0))  # the spare exists for this
        target = index_name(tid, gen_to)
        started = datetime.now(UTC)
        async with ctx.db.tenant(tid) as tx:
            docs = await tx.all(I.DOCUMENTS_READY_APP)
            vocab = Vocabulary.from_rows(await tx.all(R.GLOSSARY_LIST_APP), await tx.all(R.PATTERNS_LIST_APP))
            kb = int((await tx.one(R.RAG_TENANT_APP))["kb_version"])
        chunker = Chunker(chunk_config_for(prow), counter_for(prow["profile_model"]))
        done_ids: list[uuid.UUID] = []
        failed: list[str] = []
        for n, doc in enumerate(docs, 1):
            try:
                await _index_doc(ctx, tid, target, doc, chunker, embedder, vocab, kb)
                done_ids.append(doc["id"])
            except ParseError as exc:
                failed.append(str(doc["id"]))
                async with ctx.db.tenant(tid) as tx:
                    await tx.run(I.DOCUMENT_SET_STATUS_APP, id=doc["id"], status="failed", progress=0, reason=exc.message)
            await _job(ctx, tid, job_id, stage="indexing", progress=5 + int(85 * n / max(1, len(docs))))
        # FAQs are knowledge too (doc_id faq:<id>)
        from ..db import queries_cache as QC
        from .faqs import faq_document
        async with ctx.db.tenant(tid) as tx:
            faq_rows = [f for f in await tx.all(QC.FAQS_ALL_APP) if f["is_enabled"]]
        for f in faq_rows:
            doc = faq_document(f)
            await index_chunks(ctx.search, target, tenant_id=str(tid), doc_id=f"faq:{f['id']}", doc_title=doc.title,
                               source_type="faq", chunks=chunker.chunk(doc, doc_id=f"faq:{f['id']}"), embedder=embedder,
                               vocab=vocab, kb_version=kb)
        # catch-up: changed or deleted while the full pass ran
        async with ctx.db.tenant(tid) as tx:
            changed = await tx.all(I.DOCUMENTS_CHANGED_SINCE_APP, since=started, generation=gen_to)
            deleted = await tx.all(I.DOCUMENTS_DELETED_SINCE_APP, since=started)
        for doc in changed:
            if doc["id"] not in done_ids:
                await _index_doc(ctx, tid, target, doc, chunker, embedder, vocab, kb)
                done_ids.append(doc["id"])
        for d in deleted:
            await ctx.search.delete_by_query(index=target, body={"query": {"term": {"doc_id": str(d["id"])}}},
                                             refresh=True, conflicts="proceed")
        await ctx.search.indices.refresh(index=target)
        await _job(ctx, tid, job_id, stage="switching", progress=95)
        await swap_alias(ctx.search, tenant_id=str(tid), from_generation=gen_from, to_generation=gen_to)
        async with ctx.db.platform() as tx:
            await tx.one(I.TENANT_SET_LIVE_INDEX, id=tid, generation=gen_to, profile_id=prow["profile_id"])
            await audit.platform_event(tx, audit.SYSTEM, "tenant.reindexed", tenant_id=str(tid), target_type="tenant",
                                       target_id=str(tid), after={"generation": gen_to, "documents": len(done_ids),
                                                                  "failed": len(failed), "profile": str(prow["profile_id"])})
        async with ctx.db.tenant(tid) as tx:
            if done_ids:
                await tx.run(I.DOCUMENTS_SET_GENERATION_APP, ids=[str(i) for i in done_ids], generation=gen_to)
            v = await tx.one(R.TENANT_BUMP_KB_APP)
        from .tenants import sync_versions
        await sync_versions(ctx, tid, v["kb_version"], v["config_version"], v["cache_epoch"])
        old = index_name(tid, gen_from)
        if await ctx.search.indices.exists(index=old):
            await ctx.search.indices.delete(index=old)
        target = None                                     # live now; never delete it below
        await _job(ctx, tid, job_id, status="succeeded", stage="done", progress=100,
                   error_detail=jdump({"failed_documents": failed}) if failed else None)
        return {"status": "succeeded", "generation": gen_to, "documents": len(done_ids), "failed": failed}
    except Exception as exc:
        log.exception("reindex failed", extra={"tenant_id": str(tid)})
        if target is not None and await ctx.search.indices.exists(index=target):
            await ctx.search.indices.delete(index=target)
        await _job(ctx, tid, job_id, status="failed", error_code="reindex_failed",
                   error_detail=f"Re-index stopped ({type(exc).__name__}); the previous index is still live.")
        raise
    finally:
        await ctx.redis.delete(lock)
