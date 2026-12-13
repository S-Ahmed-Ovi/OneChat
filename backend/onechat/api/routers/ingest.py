"""/v1/tenants/{tenant_id}/documents and /web-sources (Phase 3)."""
from __future__ import annotations

import uuid
from urllib.parse import quote

from fastapi import APIRouter, Depends, Query, Request, status
from fastapi.responses import StreamingResponse

from ...core.errors import NotFound
from ...db import queries_ingest as I
from ...services import crawl, documents
from ...services.context import AppContext
from ..deps import TenantAccess, active_tenant_admin, actor_for, get_ctx, tenant_access
from ..schemas import WebSourceIn, WebSourcePatch

router = APIRouter(prefix="/tenants/{tenant_id}", tags=["documents"])


def _uuid(value: str) -> uuid.UUID:
    try:
        return uuid.UUID(value)
    except ValueError:
        raise NotFound() from None


def _j(row: dict) -> dict:
    return {k: (str(v) if isinstance(v, uuid.UUID) else v) for k, v in row.items() if k != "storage_key"}


@router.post("/documents", status_code=status.HTTP_202_ACCEPTED)
async def upload(request: Request, filename: str = Query(min_length=1, max_length=255),
                 access: TenantAccess = Depends(active_tenant_admin), ctx: AppContext = Depends(get_ctx)):
    """Upload one file as the raw request body (``Content-Type: application/octet-stream``), name in ``?filename=``.
    The body is streamed to storage; the 50 MB (or plan) limit is enforced while it arrives. Returns 202 with the
    queued document; processing status is at GET /documents/{id}."""
    length = request.headers.get("content-length")
    return await documents.upload(ctx, access.tenant_id, filename=filename, chunks=request.stream(),
                                  content_length=int(length) if length and length.isdigit() else None,
                                  actor=actor_for(request, access.caller))


@router.get("/documents")
async def list_documents(access: TenantAccess = Depends(tenant_access), ctx: AppContext = Depends(get_ctx)):
    """Documents with status, progress, size, pages, passages and languages."""
    from ...db import queries_rag as R
    async with ctx.db.tenant(access.tenant_id) as tx:
        rows = await tx.all(R.DOCUMENTS_LIST_APP)
    return {"items": [_j(r) for r in rows], "usage": await documents.usage(ctx, access.tenant_id)}


@router.get("/documents/{document_id}")
async def get_document(document_id: str, access: TenantAccess = Depends(tenant_access), ctx: AppContext = Depends(get_ctx)):
    """One document with its latest job."""
    return await documents.get(ctx, access.tenant_id, _uuid(document_id))


@router.get("/documents/{document_id}/original")
async def download_original(document_id: str, access: TenantAccess = Depends(tenant_access), ctx: AppContext = Depends(get_ctx)):
    """A short-lived signed link to download the original file."""
    async with ctx.db.tenant(access.tenant_id) as tx:
        row = await tx.one(I.DOCUMENT_GET_APP, id=_uuid(document_id))
    if row is None:
        raise NotFound("Document not found.")
    fh = ctx.storage.open(access.tenant_id, row["storage_key"])

    def body():
        with fh:
            while chunk := fh.read(64 * 1024):
                yield chunk
    name = (row["original_filename"] or "document").rsplit("/", 1)[-1][:200] or "document"
    return StreamingResponse(body(), media_type="application/octet-stream", headers={
        "Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}", "X-Content-Type-Options": "nosniff",
        "Cache-Control": "no-store"})


@router.delete("/documents/{document_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_document(document_id: str, request: Request, access: TenantAccess = Depends(active_tenant_admin),
                          ctx: AppContext = Depends(get_ctx)):
    """Delete a document, its passages and the cached answers that used it."""
    await documents.delete(ctx, access.tenant_id, _uuid(document_id), actor_for(request, access.caller))


@router.post("/documents/{document_id}/reindex", status_code=status.HTTP_202_ACCEPTED)
async def reindex_document(document_id: str, request: Request, access: TenantAccess = Depends(active_tenant_admin),
                           ctx: AppContext = Depends(get_ctx)):
    """Re-read and re-embed one document."""
    return await documents.reindex(ctx, access.tenant_id, _uuid(document_id), actor_for(request, access.caller))


@router.get("/jobs")
async def list_jobs(limit: int = 50, access: TenantAccess = Depends(tenant_access), ctx: AppContext = Depends(get_ctx)):
    """Recent ingestion, crawl and re-index jobs."""
    async with ctx.db.tenant(access.tenant_id) as tx:
        return [_j(r) for r in await tx.all(I.JOBS_LIST_APP, limit=max(1, min(limit, 200)))]


# ------------------------------------------------------------------------------------------- web sources
@router.get("/web-sources")
async def list_sources(access: TenantAccess = Depends(tenant_access), ctx: AppContext = Depends(get_ctx)):
    """Websites being crawled, with last crawl result and page counts."""
    async with ctx.db.tenant(access.tenant_id) as tx:
        return [_j(r) for r in await tx.all(I.WEB_SOURCES_LIST_APP)]


@router.post("/web-sources", status_code=status.HTTP_201_CREATED)
async def create_source(body: WebSourceIn, request: Request, access: TenantAccess = Depends(active_tenant_admin),
                        ctx: AppContext = Depends(get_ctx)):
    """Add a website (same registered domain only) and start the first crawl."""
    return await crawl.create_source(ctx, access.tenant_id, body.model_dump(), actor_for(request, access.caller),
                                     resolver=getattr(ctx, "crawl_resolver", None))


@router.patch("/web-sources/{source_id}")
async def update_source(source_id: str, body: WebSourcePatch, request: Request,
                        access: TenantAccess = Depends(active_tenant_admin), ctx: AppContext = Depends(get_ctx)):
    """Change include/exclude patterns, depth, schedule, or pause crawling."""
    return await crawl.update_source(ctx, access.tenant_id, _uuid(source_id), body.model_dump(exclude_none=True),
                                     actor_for(request, access.caller))


@router.delete("/web-sources/{source_id}")
async def delete_source(source_id: str, request: Request, access: TenantAccess = Depends(active_tenant_admin),
                        ctx: AppContext = Depends(get_ctx)):
    """Remove a website and the pages read from it."""
    removed = await crawl.delete_source(ctx, access.tenant_id, _uuid(source_id), actor_for(request, access.caller))
    return {"documents_removed": removed}


@router.post("/web-sources/{source_id}/crawl", status_code=status.HTTP_202_ACCEPTED)
async def crawl_now(source_id: str, request: Request, access: TenantAccess = Depends(active_tenant_admin),
                    ctx: AppContext = Depends(get_ctx)):
    """Crawl now (changed pages only, by content hash)."""
    return await crawl.request_crawl(ctx, access.tenant_id, _uuid(source_id), actor_for(request, access.caller))
