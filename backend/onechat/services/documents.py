"""Document uploads and lifecycle: streaming upload with early type checks, quotas, dedupe, optional virus scan,
queueing, delete, re-index, status."""
from __future__ import annotations

import hashlib
import uuid
from collections.abc import AsyncIterator

from ..core.errors import AppError, Conflict, NotFound, ServiceUnavailable, ValidationFailed
from ..core.ids import uuid7
from ..db import queries_ingest as I
from ..db import queries_rag as R
from ..db.engine import jdump
from ..ingest import filetypes as F
from ..ingest.clamav import scan_file
from ..ingest.parsers import title_from_filename
from ..search.resolver import alias_name
from ..storage.service import StorageError
from . import audit
from .audit import Actor

SNIFF_BYTES = 8192


class TooLarge(AppError):
    status_code = 413
    code = "file_too_large"


class QuotaExceeded(AppError):
    status_code = 413
    code = "quota_exceeded"


class UploadRejected(AppError):
    status_code = 415
    code = "file_rejected"


def queue_for(kind: str) -> str:
    return "ocr" if kind in F.IMAGE_KINDS else "ingest"


def _mb(n: int) -> str:
    return f"{n / 1024 / 1024:.0f} MB" if n >= 1024 * 1024 else f"{max(1, n // 1024)} KB"


async def _limits(ctx, tid) -> tuple[dict, dict]:
    async with ctx.db.tenant(tid) as tx:
        return await tx.one(I.PLAN_LIMITS_APP), await tx.one(I.QUOTA_USAGE_APP)


async def upload(ctx, tenant_id, *, filename: str, chunks: AsyncIterator[bytes], content_length: int | None,
                 actor: Actor) -> dict:
    tid = uuid.UUID(str(tenant_id))
    filename = (filename or "").strip()[:255]
    if not filename:
        raise ValidationFailed("Give the file name.", details={"field": "filename"})
    limits, usage = await _limits(ctx, tid)
    max_file = min(int(limits["max_file_bytes"]), F.MAX_FILE_BYTES)
    if content_length is not None and content_length > max_file:
        raise TooLarge(f"The file is larger than {_mb(max_file)}, the limit on your plan.")
    if usage["documents"] - usage["web_documents"] >= limits["max_documents"]:
        raise QuotaExceeded(f"Your plan allows {limits['max_documents']} documents. Delete some or upgrade to add more.")
    if content_length is not None and usage["bytes"] + content_length > limits["max_storage_bytes"]:
        raise QuotaExceeded(f"This file would take you over your plan's {_mb(limits['max_storage_bytes'])} of storage.")
    # Reject unsupported extensions before reading a single byte.
    if F.EXTENSIONS.get(F.extension_of(filename)) is None:
        raise UploadRejected(f"This file type isn't supported. You can upload {F.SUPPORTED_LABEL}.")

    doc_id = uuid7()
    ext = F.extension_of(filename)
    key = ctx.storage.key(tid, "uploads", f"{doc_id}.{ext}")
    digest = hashlib.sha256()
    state: dict = {"head": b"", "detected": None}

    async def guarded() -> AsyncIterator[bytes]:
        async for chunk in chunks:
            if not chunk:
                continue
            digest.update(chunk)
            if state["detected"] is None:
                state["head"] += chunk
                if len(state["head"]) >= SNIFF_BYTES:
                    state["detected"] = F.sniff(state["head"], filename)
            yield chunk
        if state["detected"] is None:
            state["detected"] = F.sniff(state["head"], filename)

    try:
        size = await ctx.storage.write_async(tid, key, guarded(), max_file)
    except F.Rejected as exc:
        raise UploadRejected(exc.message, code=exc.code) from None
    except StorageError:
        raise TooLarge(f"The file is larger than {_mb(max_file)}, the limit on your plan.") from None

    def discard() -> None:
        ctx.storage.delete(tid, key)

    detected: F.Detected = state["detected"]
    try:
        with ctx.storage.local_path(tid, key) as path:
            F.confirm(path, detected)
            if ctx.settings.clamd_host:
                scan = await scan_file(ctx.settings.clamd_host, ctx.settings.clamd_port, path)
                if scan.clean is False:
                    raise UploadRejected("The file was flagged by the virus scanner and was not kept.", code="virus_found")
                if scan.clean is None and ctx.settings.clamav_required:
                    raise ServiceUnavailable("The virus scanner is unavailable. Try again in a few minutes.",
                                             code="scanner_unavailable")
    except F.Rejected as exc:
        discard()
        raise UploadRejected(exc.message, code=exc.code) from None
    except AppError:
        discard()
        raise

    sha = digest.digest()
    limits, usage = await _limits(ctx, tid)
    if usage["bytes"] + size > limits["max_storage_bytes"]:
        discard()
        raise QuotaExceeded(f"This file would take you over your plan's {_mb(limits['max_storage_bytes'])} of storage.")
    job_id = uuid7()
    async with ctx.db.tenant(tid) as tx:
        existing = await tx.one(R.DOCUMENT_BY_SHA_APP, sha256=sha)
        if existing:
            discard()
            raise Conflict("This file is already in your knowledge base.", code="duplicate_document",
                           details={"document_id": str(existing["id"]), "title": existing["title"]})
        row = await tx.one(I.DOCUMENT_INSERT_QUEUED_APP, id=doc_id, title=title_from_filename(filename), source_type="upload",
                           web_source_id=None, original_filename=filename, detected_type=detected.kind, size_bytes=size,
                           sha256=sha, storage_key=key, created_by=uuid.UUID(actor.user_id) if actor.user_id else None)
        await tx.run(I.JOB_INSERT_APP, id=job_id, document_id=doc_id, kind="ingest", params=jdump({"kind": detected.kind}))
        await audit.tenant_event(tx, actor, "document.uploaded", target_type="document", target_id=str(doc_id),
                                 after={"filename": filename, "size": size, "type": detected.kind})
    ctx.enqueue("ingest_document", _queue=queue_for(detected.kind), tenant_id=str(tid), document_id=str(doc_id),
                job_id=str(job_id))
    return _doc_out(row) | {"job_id": str(job_id)}


def _doc_out(row: dict) -> dict:
    out = {}
    for k, v in row.items():
        if k == "storage_key":
            continue
        out[k] = str(v) if isinstance(v, uuid.UUID) else v
    return out


async def get(ctx, tenant_id, doc_id: uuid.UUID) -> dict:
    async with ctx.db.tenant(tenant_id) as tx:
        row = await tx.one(I.DOCUMENT_GET_APP, id=doc_id)
        if row is None:
            raise NotFound("Document not found.")
        jobs = await tx.all(I.JOBS_FOR_DOCUMENT_APP, document_id=doc_id)
    return _doc_out(row) | {"jobs": [_doc_out(j) for j in jobs]}


async def delete(ctx, tenant_id, doc_id: uuid.UUID, actor: Actor) -> None:
    tid = uuid.UUID(str(tenant_id))
    async with ctx.db.tenant(tid) as tx:
        row = await tx.one(I.DOCUMENT_SOFT_DELETE_APP, id=doc_id)
        if row is None:
            raise NotFound("Document not found.")
        v = await tx.one(R.TENANT_BUMP_KB_APP)
        await audit.tenant_event(tx, actor, "document.deleted", target_type="document", target_id=str(doc_id))
    await delete_chunks(ctx, tid, str(doc_id))
    ctx.storage.delete(tid, row["storage_key"])
    from .tenants import sync_versions
    await sync_versions(ctx, tid, v["kb_version"], v["config_version"], v["cache_epoch"])


async def delete_chunks(ctx, tid, doc_id: str) -> None:
    """Remove a document's chunks from the live index and, during a blue/green re-index, from the next one too."""
    from ..search.resolver import index_name
    targets = [alias_name(tid)]
    async with ctx.db.platform() as tx:
        state = await tx.one(I.TENANT_INDEX_STATE, id=tid)
    if state and state["reindex_target_generation"]:
        nxt = index_name(tid, state["reindex_target_generation"])
        if await ctx.search.indices.exists(index=nxt):
            targets.append(nxt)
    for t in targets:
        await ctx.search.delete_by_query(index=t, body={"query": {"term": {"doc_id": doc_id}}}, refresh=True,
                                         conflicts="proceed")


async def reindex(ctx, tenant_id, doc_id: uuid.UUID, actor: Actor) -> dict:
    tid = uuid.UUID(str(tenant_id))
    job_id = uuid7()
    async with ctx.db.tenant(tid) as tx:
        row = await tx.one(I.DOCUMENT_GET_APP, id=doc_id)
        if row is None:
            raise NotFound("Document not found.")
        if row["source_type"] != "upload":
            raise Conflict("Web pages are refreshed by re-crawling their website source.", code="web_document")
        if row["status"] not in ("ready", "failed"):
            raise Conflict("This document is already being processed.", code="in_progress")
        await tx.run(I.DOCUMENT_SET_STATUS_APP, id=doc_id, status="queued", progress=0, reason=None)
        await tx.run(I.JOB_INSERT_APP, id=job_id, document_id=doc_id, kind="reindex_doc", params=jdump({}))
        await audit.tenant_event(tx, actor, "document.reindex_requested", target_type="document", target_id=str(doc_id))
    ctx.enqueue("ingest_document", _queue=queue_for(row["detected_type"]), tenant_id=str(tid), document_id=str(doc_id),
                job_id=str(job_id))
    return {"document_id": str(doc_id), "job_id": str(job_id)}


async def usage(ctx, tenant_id) -> dict:
    limits, used = await _limits(ctx, uuid.UUID(str(tenant_id)))
    return {"documents": used["documents"], "max_documents": limits["max_documents"], "bytes": int(used["bytes"]),
            "max_bytes": int(limits["max_storage_bytes"]), "max_file_bytes": min(int(limits["max_file_bytes"]), F.MAX_FILE_BYTES),
            "web_sources_allowed": limits["max_web_sources"], "pages_per_crawl": limits["max_pages_per_crawl"],
            "supported": F.SUPPORTED_LABEL}
