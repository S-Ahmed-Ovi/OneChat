"""Worker side of ingestion: stored file → parse → chunk → embed → index → ready.

Status moves queued → parsing → chunking → embedding → indexing → ready (or failed), with progress, on both the
document and its job row, so the console can show it live.

Errors:
* Permanent (unreadable file, no text, encrypted, unsupported) → document "failed" with a message for the uploader.
  No retry.
* Transient (embedding service or OpenSearch unreachable) → document back to "queued" with "Retrying…", and
  ``TransientError`` is raised so Celery retries with back-off (30 s, 2 min, 8 min). After the last attempt the
  document fails with a message that says to re-index later.
* Anything unexpected → logged with ids, document "failed" with a generic message; never the exception text.

During a blue/green re-index the document is written to the live index AND to the next generation (with that
generation's embedding model), so nothing uploaded during the switch is lost.
"""
from __future__ import annotations

import asyncio
import logging
import time
import uuid

from ..db import queries_ingest as I
from ..db import queries_rag as R
from ..db.engine import jdump
from ..rag.chunking import Chunker
from ..rag.embedding import EmbeddingError
from ..rag.indexer import index_chunks
from ..rag.tokens import counter_for
from ..search.resolver import index_name
from .parsers import ParseError, ParseResult, parse_file, title_from_filename

log = logging.getLogger("onechat.ingest")
MAX_ATTEMPTS = 3


class TransientError(Exception):
    """Retry later (Celery back-off)."""


async def _status(ctx, tid, doc_id, job_id, *, status: str, progress: int, reason: str | None = None,
                  job_status: str = "running", error_code: str | None = None) -> None:
    async with ctx.db.tenant(tid) as tx:
        await tx.run(I.DOCUMENT_SET_STATUS_APP, id=doc_id, status=status, progress=progress, reason=reason)
        if job_id:
            await tx.run(I.JOB_UPDATE_APP, id=job_id, status=job_status, stage=status, progress=progress,
                         error_code=error_code, error_detail=reason)


async def ingest_document(ctx, tenant_id: str, document_id: str, job_id: str | None = None, attempt: int = 1) -> dict:
    tid, doc_id = uuid.UUID(tenant_id), uuid.UUID(document_id)
    jid = uuid.UUID(job_id) if job_id else None
    t0 = time.perf_counter()
    async with ctx.db.tenant(tid) as tx:
        doc = await tx.one(I.DOCUMENT_GET_APP, id=doc_id)
    if doc is None:                                     # deleted meanwhile
        if jid:
            async with ctx.db.tenant(tid) as tx:
                await tx.run(I.JOB_UPDATE_APP, id=jid, status="cancelled", stage=None, progress=0, error_code=None,
                             error_detail="The document was deleted.")
        return {"status": "cancelled"}
    try:
        await _status(ctx, tid, doc_id, jid, status="parsing", progress=5)
        with ctx.storage.local_path(tid, doc["storage_key"]) as path:
            parsed: ParseResult = await asyncio.to_thread(parse_file, path, doc["detected_type"], title=doc["title"])
        if doc["source_type"] == "web":
            parsed.doc.url = doc["original_filename"]          # web pages keep their URL as the "file name"
        if parsed.doc.title and doc["original_filename"] and doc["title"] == title_from_filename(doc["original_filename"]) \
                and parsed.doc.title != doc["title"]:
            async with ctx.db.tenant(tid) as tx:
                await tx.run(I.DOCUMENT_SET_TITLE_APP, id=doc_id, title=parsed.doc.title[:300])
        await _status(ctx, tid, doc_id, jid, status="chunking", progress=35)
        from ..services.knowledge import load_setup
        setup = await load_setup(ctx, tid)
        chunker = Chunker(setup.chunk_config, counter_for(setup.row["profile_model"]))
        chunks = chunker.chunk(parsed.doc, doc_id=str(doc_id))
        if not any(c.kind == "child" for c in chunks):
            raise ParseError("no_text", "No readable text was found in this file.")
        await _status(ctx, tid, doc_id, jid, status="embedding", progress=55)
        kb_next = int(setup.row["kb_version"]) + 1
        result = await index_chunks(ctx.search, setup.rag.alias, tenant_id=str(tid), doc_id=str(doc_id),
                                    doc_title=parsed.doc.title or doc["title"], source_type=doc["source_type"], chunks=chunks,
                                    embedder=setup.embedder, vocab=setup.rag.vocab, kb_version=kb_next,
                                    url=parsed.doc.url, refresh="wait_for")
        await _status(ctx, tid, doc_id, jid, status="indexing", progress=90)
        await _mirror_to_next_generation(ctx, tid, setup, parsed, chunks, doc, kb_next)
    except ParseError as exc:
        await _status(ctx, tid, doc_id, jid, status="failed", progress=0, reason=exc.message, job_status="failed",
                      error_code=exc.code)
        return {"status": "failed", "code": exc.code}
    except (EmbeddingError, OSError, TimeoutError, ConnectionError) as exc:
        if attempt >= MAX_ATTEMPTS:
            await _status(ctx, tid, doc_id, jid, status="failed", progress=0, job_status="failed", error_code="service_unavailable",
                          reason="The embedding or search service was unavailable. Re-index this document later.")
            return {"status": "failed", "code": "service_unavailable"}
        await _status(ctx, tid, doc_id, jid, status="queued", progress=0, reason="Retrying…", job_status="queued",
                      error_code="retrying")
        raise TransientError(type(exc).__name__) from None
    except Exception:
        log.exception("ingest failed", extra={"tenant_id": str(tid), "document_id": str(doc_id)})
        await _status(ctx, tid, doc_id, jid, status="failed", progress=0, job_status="failed", error_code="internal_error",
                      reason="Something went wrong while processing this file. Try re-indexing it.")
        return {"status": "failed", "code": "internal_error"}

    langs = sorted({c.language for c in chunks if c.kind == "child" and c.language in ("bn", "en", "mixed")})
    async with ctx.db.tenant(tid) as tx:
        await tx.run(R.DOCUMENT_READY_APP, id=doc_id, chunk_count=result.children, token_count=result.tokens,
                     page_count=parsed.page_count, languages=langs, generation=int(setup.row["index_generation"] or 1),
                     kb_version=kb_next)
        v = await tx.one(R.TENANT_BUMP_KB_APP)
        if jid:
            await tx.run(I.JOB_UPDATE_APP, id=jid, status="succeeded", stage="ready", progress=100, error_code=None,
                         error_detail=jdump({"warnings": parsed.warnings, "ocr_pages": parsed.ocr_pages})
                         if parsed.warnings or parsed.ocr_pages else None)
    from ..services.tenants import sync_versions
    await sync_versions(ctx, tid, v["kb_version"], v["config_version"], v["cache_epoch"])
    return {"status": "ready", "chunks": result.children, "parents": result.parents, "ocr_pages": parsed.ocr_pages,
            "ms": int((time.perf_counter() - t0) * 1000)}


async def _mirror_to_next_generation(ctx, tid, setup, parsed, chunks, doc, kb_version) -> None:
    async with ctx.db.platform() as tx:
        state = await tx.one(I.TENANT_INDEX_STATE, id=tid)
    gen = state and state["reindex_target_generation"]
    if not gen:
        return
    target = index_name(tid, gen)
    if not await ctx.search.indices.exists(index=target):
        return                                           # the re-index has not created it yet; its full pass will include us
    from ..services.knowledge import chunk_config_for
    from ..services.reindex import embedder_for_profile
    emb, row = await embedder_for_profile(ctx, state["embedding_profile_id"])
    next_chunks = Chunker(chunk_config_for(row), counter_for(row["profile_model"])).chunk(parsed.doc, doc_id=str(doc["id"]))
    await index_chunks(ctx.search, target, tenant_id=str(tid), doc_id=str(doc["id"]), doc_title=parsed.doc.title or doc["title"],
                       source_type=doc["source_type"], chunks=next_chunks, embedder=emb, vocab=setup.rag.vocab,
                       kb_version=kb_version)
