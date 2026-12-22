"""/v1/platform/* - platform admin only."""
from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, Query, Request, status

from ...core.errors import Conflict, NotFound, ValidationFailed
from ...db import queries as Q
from ...db import queries_platform as P
from ...db.engine import jload
from ...services import audit, providers, subscriptions, tenants
from ...services import auth as auth_svc
from ...services import platform_admin as admin_svc
from ...services.context import AppContext
from ..deps import Caller, actor_for, get_ctx, platform_admin
from ..routers.system import component_status
from ..schemas import (
    BulkTenantsIn,
    KeyIn,
    KeyStatusIn,
    KeyTestIn,
    MarkPaidIn,
    ModelIn,
    ModelListIn,
    NoticeIn,
    PlanIn,
    PlanPatch,
    PriceIn,
    ProcessingPolicyIn,
    ProfileIn,
    ProviderIn,
    ProviderPatch,
    ReasonIn,
    SubscriptionPatch,
    UserPatch,
)

router = APIRouter(prefix="/platform", tags=["platform"], dependencies=[Depends(platform_admin)])


def _j(row: dict | None) -> dict | None:
    if row is None:
        return None
    return {k: (str(v) if isinstance(v, uuid.UUID) else (jload(v) if k in ("before", "after", "current_price") else v))
            for k, v in row.items()}


def _uuid(value: str) -> uuid.UUID:
    try:
        return uuid.UUID(value)
    except ValueError:
        raise NotFound() from None


# =========================================================================== tenants
@router.get("/tenants")
async def list_tenants(status_: str | None = Query(default=None, alias="status"), plan: str | None = None, q: str | None = None,
                       before: datetime | None = None, limit: int = 50, ctx: AppContext = Depends(get_ctx)):
    """Pending workspaces first, then newest. q matches name, slug or a member's email. counts are per status."""
    if status_ and status_ not in ("pending", "active", "suspended", "rejected", "deleting"):
        raise ValidationFailed("Unknown status filter.")
    limit = max(1, min(limit, 200))
    async with ctx.db.platform() as tx:
        rows = await tx.all(P.TENANTS_SEARCH, status=status_, plan=plan or None, q=(q or "").strip() or None, before=before,
                            limit=limit)
        counts = await tx.all(P.TENANT_STATUS_COUNTS)
    return {"items": [_j(r) for r in rows], "counts": {r["status"]: int(r["n"]) for r in counts},
            "next_before": rows[-1]["created_at"] if len(rows) == limit else None}


@router.get("/tenants/{tenant_id}/export")
async def export_tenant(tenant_id: uuid.UUID, request: Request, caller: Caller = Depends(platform_admin),
                        ctx: AppContext = Depends(get_ctx)):
    """Download a workspace's data (rows as JSON Lines and original files) as one zip, e.g. before a hard delete."""
    from ...services import export
    return await export.export_response(ctx, tenant_id, actor_for(request, caller))


@router.post("/tenants/bulk")
async def bulk_tenants(body: BulkTenantsIn, request: Request, caller: Caller = Depends(platform_admin),
                       ctx: AppContext = Depends(get_ctx)):
    """approve, reject, suspend or reactivate up to 50 workspaces; each succeeds or fails on its own."""
    return await admin_svc.bulk(ctx, body.action, [str(i) for i in body.ids], body.reason, actor_for(request, caller))


@router.get("/tenants/{tenant_id}")
async def get_tenant(tenant_id: str, ctx: AppContext = Depends(get_ctx)):
    """Workspace detail: owners, recent jobs, subscription and usage this month."""
    tid = _uuid(tenant_id)
    async with ctx.db.platform() as tx:
        tenant = await tx.one(Q.TENANT_GET, id=tid)
        if not tenant:
            raise NotFound("Workspace not found.")
        owners = await tx.all(Q.TENANT_OWNERS, tenant_id=tid)
        jobs = await tx.all(Q.JOBS_FOR_TENANT_PLATFORM, tenant_id=tid, limit=10)
        sub = await tx.one(Q.SUBSCRIPTION_GET, tenant_id=tid)
        usage = await tx.one(P.TENANT_USAGE_SUMMARY, tenant_id=tid)
    return {"tenant": _j(tenant), "owners": [_j(o) for o in owners], "jobs": [_j(j) for j in jobs], "subscription": _j(sub),
            "usage": {k: (int(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else v) for k, v in (usage or {}).items()}}


@router.post("/tenants/{tenant_id}/approve", status_code=status.HTTP_202_ACCEPTED)
async def approve(tenant_id: str, request: Request, caller: Caller = Depends(platform_admin), ctx: AppContext = Depends(get_ctx)):
    """Approve a pending workspace: provision index, storage and a website key; the owner can start at the next sign-in."""
    return await tenants.approve(ctx, tenant_id, actor_for(request, caller))


@router.post("/tenants/{tenant_id}/reject", status_code=status.HTTP_204_NO_CONTENT)
async def reject(tenant_id: str, body: ReasonIn, request: Request, caller: Caller = Depends(platform_admin),
                 ctx: AppContext = Depends(get_ctx)):
    """Reject a pending workspace with a reason (shown to its owner in the console)."""
    await tenants.reject(ctx, tenant_id, body.reason, actor_for(request, caller))


@router.post("/tenants/{tenant_id}/suspend", status_code=status.HTTP_204_NO_CONTENT)
async def suspend(tenant_id: str, body: ReasonIn, request: Request, caller: Caller = Depends(platform_admin),
                  ctx: AppContext = Depends(get_ctx)):
    """Suspend a workspace with a reason: the widget stops answering, the console becomes read-only."""
    await tenants.suspend(ctx, tenant_id, body.reason, actor_for(request, caller))


@router.post("/tenants/{tenant_id}/reactivate", status_code=status.HTTP_204_NO_CONTENT)
async def reactivate(tenant_id: str, request: Request, caller: Caller = Depends(platform_admin), ctx: AppContext = Depends(get_ctx)):
    """Reactivate a suspended workspace."""
    await tenants.reactivate(ctx, tenant_id, actor_for(request, caller))


@router.post("/tenants/{tenant_id}/provision", status_code=status.HTTP_202_ACCEPTED)
async def retry_provision(tenant_id: str, ctx: AppContext = Depends(get_ctx)):
    """Re-run provisioning (idempotent), e.g. after adding OpenSearch capacity."""
    ctx.enqueue("provision_tenant", tenant_id=str(_uuid(tenant_id)), job_id=None)
    return {"status": "queued"}


@router.post("/tenants/{tenant_id}/reindex", status_code=status.HTTP_202_ACCEPTED)
async def rebuild_index(tenant_id: str, request: Request, caller: Caller = Depends(platform_admin),
                        ctx: AppContext = Depends(get_ctx)):
    """Blue/green rebuild of the workspace index with its assigned embedding profile. Answers keep working from the
    current index until the new one is complete."""
    from ...services import reindex
    return await reindex.request(ctx, _uuid(tenant_id), actor_for(request, caller))


@router.delete("/tenants/{tenant_id}")
async def delete_tenant(tenant_id: str, confirm_slug: str, request: Request, caller: Caller = Depends(platform_admin),
                        ctx: AppContext = Depends(get_ctx)):
    """Hard-delete a workspace: index, files, cache and rows (irreversible)."""
    tid = _uuid(tenant_id)
    async with ctx.db.platform() as tx:
        tenant = await tx.one(Q.TENANT_GET, id=tid)
    if not tenant:
        raise NotFound("Workspace not found.")
    if confirm_slug != tenant["slug"]:
        raise ValidationFailed("Type the workspace address to confirm deletion.", details={"field": "confirm_slug"})
    return await tenants.hard_delete(ctx, str(tid), actor_for(request, caller))


@router.put("/tenants/{tenant_id}/processing-policy")
async def processing_policy(tenant_id: str, body: ProcessingPolicyIn, request: Request, caller: Caller = Depends(platform_admin),
                            ctx: AppContext = Depends(get_ctx)):
    """Switch standard/private processing; a profile change re-indexes in the background."""
    return await tenants.set_processing_policy(ctx, tenant_id, body.processing_mode, body.embedding_profile_id,
                                               actor_for(request, caller))


@router.put("/tenants/{tenant_id}/models", status_code=status.HTTP_204_NO_CONTENT)
async def tenant_models(tenant_id: str, body: ModelListIn, request: Request, caller: Caller = Depends(platform_admin),
                        ctx: AppContext = Depends(get_ctx)):
    """Set the workspace's model chain (overrides the plan's)."""
    await providers.set_tenant_models(ctx, tenant_id, body.model_ids, actor_for(request, caller))


@router.get("/tenants/{tenant_id}/subscription")
async def get_subscription(tenant_id: str, ctx: AppContext = Depends(get_ctx)):
    """Subscription and payment records of one workspace."""
    return await subscriptions.get(ctx, str(_uuid(tenant_id)))


@router.patch("/tenants/{tenant_id}/subscription")
async def patch_subscription(tenant_id: str, body: SubscriptionPatch, request: Request, caller: Caller = Depends(platform_admin),
                             ctx: AppContext = Depends(get_ctx)):
    """Change plan or subscription status."""
    return await subscriptions.update(ctx, str(_uuid(tenant_id)), body.model_dump(exclude_unset=True), actor_for(request, caller))


@router.post("/tenants/{tenant_id}/subscription/mark-paid", status_code=status.HTTP_201_CREATED)
async def mark_paid(tenant_id: str, body: MarkPaidIn, request: Request, caller: Caller = Depends(platform_admin),
                    ctx: AppContext = Depends(get_ctx)):
    """Record a manual payment and extend the paid period."""
    return await subscriptions.mark_paid(ctx, str(_uuid(tenant_id)), body.model_dump(), actor_for(request, caller))


# =========================================================================== users
@router.get("/users")
async def list_users(q: str | None = None, status_: str | None = Query(default=None, alias="status"), admins: bool | None = None,
                     before: datetime | None = None, limit: int = 50, ctx: AppContext = Depends(get_ctx)):
    """Users with search (email, name), status and platform-admin filters, and their workspaces."""
    if status_ and status_ not in ("active", "disabled"):
        raise ValidationFailed("Unknown status filter.")
    async with ctx.db.platform() as tx:
        rows = await tx.all(P.USERS_SEARCH, q=(q or "").strip() or None, status=status_, admins=admins, before=before,
                            limit=max(1, min(limit, 200)))
    return {"items": [{**_j(r), "workspaces": jload(r["workspaces"])} for r in rows]}


@router.patch("/users/{user_id}")
async def patch_user(user_id: str, body: UserPatch, request: Request, caller: Caller = Depends(platform_admin),
                     ctx: AppContext = Depends(get_ctx)):
    """Enable or disable a user, or grant or remove platform admin (not on yourself)."""
    uid = _uuid(user_id)
    if str(uid) == caller.user_id and (body.status == "disabled" or body.is_platform_admin is False):
        raise Conflict("You cannot disable or demote your own account.", code="self_lockout")
    async with ctx.db.platform() as tx:
        row = await tx.one(Q.USER_UPDATE_ADMIN, id=uid, status=body.status, is_platform_admin=body.is_platform_admin)
        if not row:
            raise NotFound("User not found.")
        if body.status == "disabled":
            await tx.run(Q.REFRESH_REVOKE_USER, user_id=uid)
        await audit.platform_event(tx, actor_for(request, caller), "user.updated", target_type="user", target_id=str(uid),
                                   after=body.model_dump(exclude_none=True))
    return _j(row)


@router.post("/users/{user_id}/reset-password")
async def reset_user_password(user_id: str, request: Request, caller: Caller = Depends(platform_admin),
                              ctx: AppContext = Depends(get_ctx)):
    """Issue a one-time temporary password (shown once, never stored). The user is signed out everywhere and must
    choose a new password at the next sign-in. This replaces password-reset email."""
    uid = _uuid(user_id)
    if str(uid) == caller.user_id:
        raise Conflict("Change your own password under Account instead.", code="self_reset")
    temp = await auth_svc.admin_reset_password(ctx, str(uid), actor=actor_for(request, caller))
    return {"temporary_password": temp}


# =========================================================================== plans
@router.get("/plans")
async def list_plans(ctx: AppContext = Depends(get_ctx)):
    """Plans with all quotas and prices."""
    async with ctx.db.platform() as tx:
        return [_j(r) for r in await tx.all(Q.PLANS_LIST)]


@router.post("/plans", status_code=status.HTTP_201_CREATED)
async def create_plan(body: PlanIn, request: Request, caller: Caller = Depends(platform_admin), ctx: AppContext = Depends(get_ctx)):
    """Create a plan."""
    async with ctx.db.platform() as tx:
        row = await tx.one(Q.PLAN_INSERT, **body.model_dump())
        await audit.platform_event(tx, actor_for(request, caller), "plan.created", target_type="plan", target_id=str(row["id"]),
                                   after=body.model_dump())
    return _j(row)


@router.patch("/plans/{plan_id}")
async def patch_plan(plan_id: str, body: PlanPatch, request: Request, caller: Caller = Depends(platform_admin),
                     ctx: AppContext = Depends(get_ctx)):
    """Change a plan's quotas or price (applies immediately)."""
    async with ctx.db.platform() as tx:
        row = await tx.one(Q.PLAN_UPDATE, id=_uuid(plan_id), **body.model_dump())
        if not row:
            raise NotFound("Plan not found.")
        await audit.platform_event(tx, actor_for(request, caller), "plan.updated", target_type="plan", target_id=plan_id,
                                   after=body.model_dump(exclude_none=True))
    return _j(row)


@router.put("/plans/{plan_id}/models", status_code=status.HTTP_204_NO_CONTENT)
async def plan_models(plan_id: str, body: ModelListIn, request: Request, caller: Caller = Depends(platform_admin),
                      ctx: AppContext = Depends(get_ctx)):
    """Set the default model chain for workspaces on this plan."""
    await providers.set_plan_models(ctx, plan_id, body.model_ids, actor_for(request, caller))


# =========================================================================== providers, keys, models
@router.get("/providers")
async def list_providers(ctx: AppContext = Depends(get_ctx)):
    """AI providers with privacy facts and their keys (last 4 characters only)."""
    return await providers.list_providers(ctx)


@router.post("/providers", status_code=status.HTTP_201_CREATED)
async def create_provider(body: ProviderIn, request: Request, caller: Caller = Depends(platform_admin),
                          ctx: AppContext = Depends(get_ctx)):
    """Add an AI provider."""
    return await providers.create_provider(ctx, body.model_dump(), actor_for(request, caller))


@router.patch("/providers/{provider_id}")
async def patch_provider(provider_id: str, body: ProviderPatch, request: Request, caller: Caller = Depends(platform_admin),
                         ctx: AppContext = Depends(get_ctx)):
    """Change a provider's settings or turn it off."""
    return await providers.update_provider(ctx, provider_id, body.model_dump(exclude_unset=True), actor_for(request, caller))


@router.post("/providers/{provider_id}/keys", status_code=status.HTTP_201_CREATED)
async def add_key(provider_id: str, body: KeyIn, request: Request, caller: Caller = Depends(platform_admin),
                  ctx: AppContext = Depends(get_ctx)):
    """Add an API key (encrypted at rest; never returned)."""
    return await providers.add_key(ctx, provider_id, body.label, body.secret, actor_for(request, caller))


@router.post("/providers/{provider_id}/keys/{key_id}/status", status_code=status.HTTP_204_NO_CONTENT)
async def key_status(provider_id: str, key_id: str, body: KeyStatusIn, request: Request, caller: Caller = Depends(platform_admin),
                     ctx: AppContext = Depends(get_ctx)):
    """Enable, disable or retire a key."""
    await providers.set_key_status(ctx, provider_id, key_id, body.status, actor_for(request, caller))


@router.delete("/providers/{provider_id}/keys/{key_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_key(provider_id: str, key_id: str, request: Request, caller: Caller = Depends(platform_admin),
                     ctx: AppContext = Depends(get_ctx)):
    """Delete a disabled key (its fingerprint goes too, so the key can be added to another provider). History is kept."""
    await providers.delete_key(ctx, provider_id, key_id, actor_for(request, caller))


@router.delete("/providers/{provider_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_provider(provider_id: str, request: Request, caller: Caller = Depends(platform_admin),
                          ctx: AppContext = Depends(get_ctx)):
    """Delete a provider with no usage history that no plan, workspace or embedding profile uses; otherwise 409."""
    await providers.delete_provider(ctx, provider_id, actor_for(request, caller))


@router.post("/providers/{provider_id}/keys/{key_id}/test")
async def key_test(provider_id: str, key_id: str, body: KeyTestIn, request: Request, caller: Caller = Depends(platform_admin),
                   ctx: AppContext = Depends(get_ctx)):
    """Send one tiny request with the key and report success and latency."""
    return await providers.test_key(ctx, provider_id, key_id, body.model_name, actor_for(request, caller))


@router.get("/providers/{provider_id}/balance")
async def provider_balance(provider_id: str, days: int = 30, ctx: AppContext = Depends(get_ctx)):
    """Per-key spend over N days with a daily sparkline; remaining credit when the provider reports it."""
    return await providers.balance(ctx, provider_id, days=max(1, min(days, 90)))


@router.post("/keys/rotate-kek")
async def rotate_kek(request: Request, caller: Caller = Depends(platform_admin), ctx: AppContext = Depends(get_ctx)):
    """Re-encrypt every stored key with the newest key-encryption key."""
    return await providers.rewrap_all_keys(ctx, actor_for(request, caller))


@router.get("/models")
async def list_models(ctx: AppContext = Depends(get_ctx)):
    """Models with their current prices per million tokens."""
    async with ctx.db.platform() as tx:
        return [_j(r) for r in await tx.all(Q.MODELS_LIST)]


@router.post("/models", status_code=status.HTTP_201_CREATED)
async def create_model(body: ModelIn, request: Request, caller: Caller = Depends(platform_admin), ctx: AppContext = Depends(get_ctx)):
    """Register a model, optionally with its first price."""
    data = body.model_dump()
    return await providers.create_model(ctx, data, actor_for(request, caller))


@router.post("/models/{model_id}/prices", status_code=status.HTTP_204_NO_CONTENT)
async def add_price(model_id: str, body: PriceIn, request: Request, caller: Caller = Depends(platform_admin),
                    ctx: AppContext = Depends(get_ctx)):
    """Add a price version from a date (past costs are not recalculated)."""
    await providers.add_price(ctx, model_id, body.model_dump(), actor_for(request, caller))


# =========================================================================== embedding profiles, notices
@router.get("/embedding-profiles")
async def list_profiles(ctx: AppContext = Depends(get_ctx)):
    """Embedding profiles (hosted and private) and the defaults."""
    async with ctx.db.platform() as tx:
        return [_j(r) for r in await tx.all(Q.PROFILES_LIST)]


@router.post("/embedding-profiles", status_code=status.HTTP_201_CREATED)
async def create_profile(body: ProfileIn, request: Request, caller: Caller = Depends(platform_admin),
                         ctx: AppContext = Depends(get_ctx)):
    """Create an embedding profile."""
    if body.backend == "hosted" and not body.provider_id:
        raise ValidationFailed("Choose the provider that serves this model.", details={"field": "provider_id"})
    if body.backend == "local_tei" and not body.base_url:
        raise ValidationFailed("Enter the embedding service URL.", details={"field": "base_url"})
    return await providers.create_profile(ctx, body.model_dump(), actor_for(request, caller))


@router.post("/embedding-profiles/{profile_id}/default")
async def default_profile(profile_id: str, request: Request, caller: Caller = Depends(platform_admin),
                          ctx: AppContext = Depends(get_ctx)):
    """Make a profile the default for new workspaces of its kind."""
    return await providers.set_default_profile(ctx, profile_id, actor_for(request, caller))


@router.get("/processing-notices")
async def list_notices(ctx: AppContext = Depends(get_ctx)):
    """Data-processing notice versions."""
    async with ctx.db.platform() as tx:
        return await tx.all(Q.NOTICES_LIST)


@router.post("/processing-notices", status_code=status.HTTP_201_CREATED)
async def publish_notice(body: NoticeIn, request: Request, caller: Caller = Depends(platform_admin), ctx: AppContext = Depends(get_ctx)):
    """Publish a new notice version (workspaces must accept it again)."""
    async with ctx.db.platform() as tx:
        row = await tx.one(Q.NOTICE_INSERT, body_en=body.body_en, body_bn=body.body_bn)
        await audit.platform_event(tx, actor_for(request, caller), "processing_notice.published",
                                   target_type="processing_notice", target_id=str(row["version"]))
    return row


# =========================================================================== audit, health, usage
@router.get("/audit")
async def platform_audit(tenant_id: str | None = None, action: str | None = None, actor_user_id: str | None = None,
                         before_id: int | None = None, limit: int = 50, ctx: AppContext = Depends(get_ctx)):
    """Audit log across workspaces, filtered by workspace, action prefix and actor."""
    async with ctx.db.platform() as tx:
        rows = await tx.all(Q.AUDIT_LIST_PLATFORM, tenant_id=_uuid(tenant_id) if tenant_id else None, action=action or None,
                            actor_user_id=_uuid(actor_user_id) if actor_user_id else None, before_id=before_id,
                            limit=max(1, min(limit, 200)))
    return {"items": [_j(r) for r in rows]}


@router.get("/health/components")
async def health_components(ctx: AppContext = Depends(get_ctx)):
    """Postgres, Redis and OpenSearch health, and the search shard budget."""
    components = await component_status(ctx)
    budget = ctx.shard_budget
    try:
        from ...search.provisioning import current_shard_count
        used = await current_shard_count(ctx.search)
    except Exception:
        used = None
    return {"components": components, "shards": {"used": used, "usable": budget.usable, "total": budget.total}}


@router.get("/analytics")
async def platform_analytics(days: int = 30, channel: str = "all", ctx: AppContext = Depends(get_ctx)):
    """Across all workspaces: daily answers, cache share, latency, cost, LLM errors and sign-ups; per-provider totals;
    the ten workspaces with the highest cost; workspace counts by status."""
    return await admin_svc.analytics(ctx, days=days, channel=channel)


@router.get("/usage/overview")
async def usage_overview(days: int = 30, ctx: AppContext = Depends(get_ctx)):
    """Usage-ledger totals per workspace for a period (model calls, tokens, cost)."""
    since = datetime.now(UTC) - timedelta(days=max(1, min(days, 400)))
    async with ctx.db.platform() as tx:
        return await tx.one(Q.PLATFORM_USAGE_OVERVIEW, since=since)
