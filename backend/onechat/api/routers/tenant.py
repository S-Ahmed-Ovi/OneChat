"""/v1/tenants/{tenant_id}/* - tenant self-service (Phase 1 subset)."""
from __future__ import annotations

import time
import uuid
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, Request, status

from ...core import redis_keys
from ...core.errors import Conflict, NotFound, RateLimited, ValidationFailed
from ...core.ids import uuid7, widget_public_key
from ...core.origins import InvalidOrigin, normalize_origin
from ...core.redact import for_tenant
from ...db import queries as Q
from ...db import queries_widget as W
from ...llm.types import ChatRequest, Message
from ...services import audit, providers, tenants
from ...services.context import AppContext
from ..deps import TenantAccess, active_tenant_admin, actor_for, get_ctx, tenant_access, tenant_admin
from ..schemas import ConsentIn, LlmTestIn, WidgetKeyIn, WidgetKeyPatch

router = APIRouter(prefix="/tenants/{tenant_id}", tags=["tenant"])


def _jsonable(row: dict) -> dict:
    return {k: (str(v) if isinstance(v, uuid.UUID) else v) for k, v in row.items()}


@router.get("")
async def get_tenant(access: TenantAccess = Depends(tenant_access), ctx: AppContext = Depends(get_ctx)):
    """The workspace: name, status, plan and processing mode."""
    async with ctx.db.tenant(access.tenant_id) as tx:
        tenant = await tx.one(Q.TENANT_SELF)
        consented = await tx.scalar(Q.CONSENT_LATEST_APP)
    async with ctx.db.platform() as ptx:
        notice = await ptx.one(Q.NOTICE_CURRENT)
    return {"tenant": _jsonable(tenant), "role": access.role,
            "notice": {"current_version": notice["version"] if notice else None, "accepted_version": consented,
                       "needs_acceptance": bool(notice and (consented or 0) < notice["version"])}}


@router.get("/subscription")
async def get_subscription(access: TenantAccess = Depends(tenant_access), ctx: AppContext = Depends(get_ctx)):
    """Plan, paid-until date, recorded payments and answers this month."""
    async with ctx.db.tenant(access.tenant_id) as tx:
        sub = await tx.one(Q.SUBSCRIPTION_GET_APP)
        payments = await tx.all(Q.PAYMENTS_LIST_APP, limit=24)
        since = datetime.now(UTC).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        usage = await tx.one(W.ANSWERS_SINCE_APP, since=since)
    return {"subscription": _jsonable(sub) if sub else None, "payments": [_jsonable(p) for p in payments],
            "usage_this_month": {"answers": int(usage["answers"]), "cache_hits": int(usage["cache_hits"])}}


@router.post("/consents", status_code=status.HTTP_201_CREATED)
async def accept_notice(body: ConsentIn, request: Request, access: TenantAccess = Depends(tenant_admin),
                        ctx: AppContext = Depends(get_ctx)):
    """Accept the current data-processing notice (required for private processing changes)."""
    async with ctx.db.platform() as ptx:
        notice = await ptx.one(Q.NOTICE_CURRENT)
    if not notice or notice["version"] != body.notice_version:
        raise Conflict("Accept the current version of the notice.", code="notice_outdated")
    actor = actor_for(request, access.caller)
    async with ctx.db.tenant(access.tenant_id) as tx:
        await tx.run(Q.CONSENT_INSERT_APP, id=uuid7(), user_id=uuid.UUID(access.caller.user_id),
                     notice_version=body.notice_version, ip=actor.ip, user_agent=(actor.user_agent or "")[:300] or None)
        await audit.tenant_event(tx, actor, "notice.accepted", target_type="processing_notice", target_id=str(body.notice_version))
    return {"accepted_version": body.notice_version}


# --------------------------------------------------------------------------- widget keys
def _origins(values: list[str]) -> list[str]:
    out: list[str] = []
    for v in values:
        try:
            o = normalize_origin(v)
        except InvalidOrigin as exc:
            raise ValidationFailed(f"{v}: {exc}", details={"field": "allowed_origins"}) from None  # security: user-facing
        if o not in out:
            out.append(o)
    return out


@router.get("/widget-keys")
async def list_widget_keys(access: TenantAccess = Depends(tenant_access), ctx: AppContext = Depends(get_ctx)):
    """Website keys with their allowed origins."""
    async with ctx.db.tenant(access.tenant_id) as tx:
        return [_jsonable(r) for r in await tx.all(Q.WIDGET_KEYS_LIST_APP)]


@router.post("/widget-keys", status_code=status.HTTP_201_CREATED)
async def create_widget_key(body: WidgetKeyIn, request: Request, access: TenantAccess = Depends(active_tenant_admin),
                            ctx: AppContext = Depends(get_ctx)):
    """Create a website key (public, works only on the listed origins)."""
    origins = _origins(body.allowed_origins)
    async with ctx.db.tenant(access.tenant_id) as tx:
        row = await tx.one(Q.WIDGET_KEY_INSERT_APP, id=uuid7(), public_key=widget_public_key(), name=body.name,
                           allowed_origins=origins)
        await audit.tenant_event(tx, actor_for(request, access.caller), "widget_key.created", target_type="widget_key",
                                 target_id=str(row["id"]), after={"name": body.name, "origins": origins})
    return _jsonable(row)


@router.patch("/widget-keys/{key_id}")
async def update_widget_key(key_id: uuid.UUID, body: WidgetKeyPatch, request: Request,
                            access: TenantAccess = Depends(active_tenant_admin), ctx: AppContext = Depends(get_ctx)):
    """Rename a key, change its allowed origins or its per-minute limit."""
    origins = _origins(body.allowed_origins) if body.allowed_origins is not None else None
    async with ctx.db.tenant(access.tenant_id) as tx:
        row = await tx.one(Q.WIDGET_KEY_UPDATE_APP, id=key_id, name=body.name, allowed_origins=origins)
        if not row:
            raise NotFound("Widget key not found.")
        await audit.tenant_event(tx, actor_for(request, access.caller), "widget_key.updated", target_type="widget_key",
                                 target_id=str(key_id), after=body.model_dump(exclude_none=True))
    return _jsonable(row)


@router.delete("/widget-keys/{key_id}", status_code=status.HTTP_204_NO_CONTENT)
async def revoke_widget_key(key_id: uuid.UUID, request: Request, access: TenantAccess = Depends(tenant_admin),
                            ctx: AppContext = Depends(get_ctx)):
    """Revoke a key; existing widget sessions stop at their next request."""
    async with ctx.db.tenant(access.tenant_id) as tx:
        if not await tx.one(Q.WIDGET_KEY_REVOKE_APP, id=key_id):
            raise NotFound("Widget key not found.")
        await audit.tenant_event(tx, actor_for(request, access.caller), "widget_key.revoked", target_type="widget_key",
                                 target_id=str(key_id))


# --------------------------------------------------------------------------- cache, audit, LLM smoke test
@router.post("/cache/purge")
async def purge_cache(request: Request, access: TenantAccess = Depends(tenant_admin), ctx: AppContext = Depends(get_ctx)):
    """Retire every cached answer of the workspace (new cache epoch)."""
    async with ctx.db.tenant(access.tenant_id) as tx:
        v = await tx.one(Q.TENANT_BUMP_EPOCH_APP)
        await audit.tenant_event(tx, actor_for(request, access.caller), "cache.purged")
    await tenants.sync_versions(ctx, access.tenant_id, v["kb_version"], v["config_version"], v["cache_epoch"])
    return {"cache_epoch": v["cache_epoch"]}


@router.get("/audit")
async def tenant_audit(before_id: int | None = None, limit: int = 50, access: TenantAccess = Depends(tenant_admin),
                       ctx: AppContext = Depends(get_ctx)):
    """The workspace's audit log, newest first (model details removed)."""
    async with ctx.db.tenant(access.tenant_id) as tx:
        rows = await tx.all(Q.AUDIT_LIST_APP, before_id=before_id, limit=max(1, min(limit, 200)))
    return [for_tenant(_jsonable(r)) for r in rows]     # platform entries (e.g. models assigned) lose model details


@router.post("/llm/test")
async def llm_test(body: LlmTestIn, access: TenantAccess = Depends(active_tenant_admin), ctx: AppContext = Depends(get_ctx)):
    """Smoke test of this workspace's answering chain (no retrieval); usage is recorded. Returns the reply only:
    workspace users never see the model, tokens or cost."""
    req = ChatRequest(messages=(Message("system", "Reply briefly."), Message("user", body.message)), max_tokens=body.max_tokens)
    return for_tenant(await providers.complete_for_tenant(ctx, str(access.tenant_id), req, channel="playground"))


@router.get("/usage")
async def usage(days: int = 30, access: TenantAccess = Depends(tenant_access), ctx: AppContext = Depends(get_ctx)):
    """Answers in the period. Token counts and model cost are platform-only."""
    since = datetime.now(UTC) - timedelta(days=max(1, min(days, 400)))
    async with ctx.db.tenant(access.tenant_id) as tx:
        row = await tx.one(W.ANSWERS_SINCE_APP, since=since)
    return {"days": days, "answers": int(row["answers"]), "cache_hits": int(row["cache_hits"])}


@router.get("/export")
async def export_workspace(request: Request, access: TenantAccess = Depends(tenant_admin), ctx: AppContext = Depends(get_ctx)):
    """Download everything this workspace stored as one zip: rows as JSON Lines and the original files. 3 per hour."""
    from ...core.ratelimit import Limit
    from ...services import export
    decision = await ctx.limiter.hit(redis_keys.t(access.tenant_id, "rl", "export"), Limit(limit=3, period_s=3600, burst=3),
                                     now_ms=int(time.time() * 1000))
    if not decision.allowed:
        raise RateLimited(decision.retry_after_s)
    return await export.export_response(ctx, access.tenant_id, actor_for(request, access.caller))
