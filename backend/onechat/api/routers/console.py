"""/v1/tenants/{tenant_id}/… — widget settings, brand images, embed snippet and analytics (Phase 5)."""
from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Query, Request

from ...core.errors import NotFound, ValidationFailed
from ...db import queries as Q
from ...services import analytics, branding
from ...services.context import AppContext
from ..deps import TenantAccess, actor_for, get_ctx, tenant_access, tenant_admin
from ..schemas import SettingsIn

router = APIRouter(prefix="/tenants/{tenant_id}", tags=["settings & analytics"])


@router.get("/settings")
async def get_settings(access: TenantAccess = Depends(tenant_access), ctx: AppContext = Depends(get_ctx)):
    """Active settings (full shape), the brand colour's contrast check and the last 20 versions."""
    return await branding.get_settings(ctx, access.tenant_id)


@router.put("/settings")
async def put_settings(body: SettingsIn, request: Request, access: TenantAccess = Depends(tenant_admin),
                       ctx: AppContext = Depends(get_ctx)):
    """Save a new version. Send expected_version from GET to avoid overwriting someone else's change (409)."""
    return await branding.save_settings(ctx, access.tenant_id, body.data, expected_version=body.expected_version,
                                        actor=actor_for(request, access.caller))


@router.post("/settings/images/{kind}")
async def upload_image(kind: str, request: Request, access: TenantAccess = Depends(tenant_admin),
                       ctx: AppContext = Depends(get_ctx)):
    """Raw body (PNG, JPG or WebP, ≤ 512 KB). Re-encoded as PNG and served from /assets/brand/…; put the returned
    url in settings.widget.logo_url or avatar_url and save the settings."""
    if kind not in branding.IMAGE_KINDS:
        raise NotFound()
    raw = bytearray()
    async for chunk in request.stream():
        raw += chunk
        if len(raw) > branding.MAX_IMAGE_BYTES:
            raise ValidationFailed("Images must be 512 KB or smaller.", details={"field": "file"})
    return await branding.upload_image(ctx, access.tenant_id, kind, bytes(raw), actor=actor_for(request, access.caller))


@router.get("/widget-keys/{key_id}/snippet")
async def snippet(key_id: uuid.UUID, access: TenantAccess = Depends(tenant_access), ctx: AppContext = Depends(get_ctx)):
    """The script tag to paste into the site, for one widget key."""
    async with ctx.db.tenant(access.tenant_id) as tx:
        keys = await tx.all(Q.WIDGET_KEYS_LIST_APP)
    key = next((k for k in keys if k["id"] == key_id), None)
    if key is None or key.get("revoked_at") is not None:
        raise NotFound("Widget key not found.")
    return branding.snippet_payload(ctx.settings.public_base_url, key["public_key"])


@router.get("/analytics")
async def get_analytics(days: int = Query(30), channel: str = Query("all"), access: TenantAccess = Depends(tenant_access),
                        ctx: AppContext = Depends(get_ctx)):
    """Daily series (zero-filled), totals, latency percentiles (live vs cached), top and unanswered questions."""
    return await analytics.overview(ctx, access.tenant_id, days=days, channel=channel)
