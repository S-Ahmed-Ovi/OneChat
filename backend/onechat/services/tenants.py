"""Tenant lifecycle: approve -> provision -> active; reject; suspend/reactivate; hard delete; processing policy.

Provisioning is idempotent (each step checks before acting), so a failed job can simply run again.
"""
from __future__ import annotations

import logging
import uuid
from typing import Any

from ..core import redis_keys
from ..core.errors import Conflict, NotFound, ValidationFailed
from ..core.ids import uuid7, widget_public_key
from ..db import queries as Q
from ..db.engine import jdump
from ..search import provisioning as search_prov
from ..search.mapping import EmbeddingSpec
from . import audit
from .audit import SYSTEM, Actor

log = logging.getLogger("onechat.tenants")


def _tid(value: str | uuid.UUID) -> uuid.UUID:
    try:
        return uuid.UUID(str(value))
    except ValueError:
        raise NotFound() from None


def embedding_spec(profile: dict) -> EmbeddingSpec:
    return EmbeddingSpec(profile_id=str(profile["id"]), model_name=profile["model_name"], dimension=int(profile["dimension"]),
                         query_prefix=profile["query_prefix"], passage_prefix=profile["passage_prefix"],
                         normalize=bool(profile["normalize"]))


async def sync_versions(ctx, tenant_id: uuid.UUID, kb: int, cfg: int, epoch: int) -> None:
    key = redis_keys.versions(tenant_id)
    await ctx.redis.hset(key, mapping={"kb": kb, "cfg": cfg, "epoch": epoch})
    await ctx.redis.sadd(redis_keys.persistent_registry(tenant_id), key)


# ------------------------------------------------------------------------------------------- approval
async def approve(ctx, tenant_id: str, actor: Actor) -> dict:
    tid = _tid(tenant_id)
    async with ctx.db.platform() as tx:
        tenant = await tx.one(Q.TENANT_GET, id=tid)
        if not tenant:
            raise NotFound("Workspace not found.")
        if tenant["status"] != "pending":
            raise Conflict(f"Only pending workspaces can be approved (this one is {tenant['status']}).", code="invalid_state")
        profile = await tx.one(Q.PROFILE_DEFAULT, is_private=False)
        if not profile and not tenant["embedding_profile_id"]:
            raise Conflict("Add an embedding profile and make it the default before approving workspaces (Platform > Models > Embedding profiles).",
                           code="no_embedding_profile")
        await tx.run(Q.TENANT_APPROVE, id=tid, approved_by=actor.user_id, profile_id=profile["id"] if profile else None)
        job_id = uuid7()
        await tx.run(Q.JOB_INSERT, id=job_id, tenant_id=tid, kind="provision", params=jdump({"requested_by": actor.user_id}))
        await audit.platform_event(tx, actor, "tenant.approved", tenant_id=str(tid), target_type="tenant", target_id=str(tid))
    ctx.enqueue("provision_tenant", tenant_id=str(tid), job_id=str(job_id))
    return {"tenant_id": str(tid), "job_id": str(job_id), "status": "provisioning"}


async def provision(ctx, tenant_id: str, job_id: str | None = None) -> dict:
    """Create the index + alias, Redis namespace, storage prefix and a default widget key; then mark active."""
    tid = _tid(tenant_id)
    jid = uuid.UUID(job_id) if job_id else None

    async def job(status: str, stage: str | None, progress: int, code: str | None = None, detail: str | None = None):
        if jid:
            async with ctx.db.platform() as tx:
                await tx.run(Q.JOB_UPDATE, id=jid, status=status, stage=stage, progress=progress,
                             error_code=code, error_detail=detail)

    await job("running", "index", 10)
    async with ctx.db.platform() as tx:
        tenant = await tx.one(Q.TENANT_GET, id=tid)
        if not tenant or tenant["status"] not in ("pending", "active"):
            await job("cancelled", None, 0, "invalid_state")
            return {"status": "skipped"}
        profile = await tx.one(Q.PROFILE_GET, id=tenant["embedding_profile_id"]) if tenant["embedding_profile_id"] else None
        plan = await tx.one(Q.PLAN_GET, id=tenant["plan_id"])
    if profile is None:
        await job("failed", "index", 10, "no_embedding_profile")
        raise Conflict("The workspace has no embedding profile.", code="no_embedding_profile")

    try:
        replicas = 0  # single-node deployment; plan.index_replicas applies on a cluster
        await search_prov.provision_index(ctx.search, tenant_id=str(tid), generation=int(tenant["index_generation"]),
                                          embedding=embedding_spec(profile), budget=ctx.shard_budget, replicas=replicas)
    except search_prov.ShardBudgetExceeded as exc:
        async with ctx.db.platform() as tx:
            await tx.run(Q.TENANT_SET_STATUS, id=tid, status="pending", reason="waiting_for_capacity")
        await job("failed", "index", 10, "shard_budget", str(exc))
        raise Conflict("The search service has no room for another workspace index. Free shards (delete unused "
                       "workspaces) or raise the shard budget, then approve again; the workspace stays pending.",
                       code="shard_budget") from None
    except Exception as exc:
        await job("failed", "index", 10, "search_unavailable", type(exc).__name__)
        raise

    await job("running", "namespace", 50)
    await sync_versions(ctx, tid, tenant["kb_version"], tenant["config_version"], tenant["cache_epoch"])
    ctx.storage.provision(tid)

    await job("running", "defaults", 80)
    async with ctx.db.platform() as tx:
        if not await tx.scalar(Q.WIDGET_KEY_COUNT_PLATFORM, tenant_id=tid):
            await tx.run(Q.WIDGET_KEY_INSERT_PLATFORM, id=uuid7(), tenant_id=tid, public_key=widget_public_key(),
                         name="Website", allowed_origins=[])
        await tx.run(Q.TENANT_MARK_PROVISIONED, id=tid)
        await audit.platform_event(tx, SYSTEM, "tenant.provisioned", tenant_id=str(tid), target_type="tenant",
                                   target_id=str(tid), after={"plan": plan["code"] if plan else None,
                                                              "embedding_model": profile["model_name"]})
    await job("succeeded", "done", 100)
    return {"status": "active"}


async def reject(ctx, tenant_id: str, reason: str, actor: Actor) -> None:
    tid = _tid(tenant_id)
    reason = (reason or "").strip()[:500]
    if not reason:
        raise ValidationFailed("Give a reason; the applicant sees it when they sign in.", details={"field": "reason"})
    async with ctx.db.platform() as tx:
        tenant = await tx.one(Q.TENANT_GET, id=tid)
        if not tenant:
            raise NotFound("Workspace not found.")
        if tenant["status"] != "pending":
            raise Conflict("Only pending workspaces can be rejected.", code="invalid_state")
        await tx.run(Q.TENANT_SET_STATUS, id=tid, status="rejected", reason=reason)
        await audit.platform_event(tx, actor, "tenant.rejected", tenant_id=str(tid), target_type="tenant",
                                   target_id=str(tid), after={"reason": reason})


async def suspend(ctx, tenant_id: str, reason: str, actor: Actor) -> None:
    tid = _tid(tenant_id)
    reason = (reason or "").strip()[:500] or "suspended by platform admin"
    async with ctx.db.platform() as tx:
        tenant = await tx.one(Q.TENANT_GET, id=tid)
        if not tenant:
            raise NotFound("Workspace not found.")
        if tenant["status"] != "active":
            raise Conflict("Only active workspaces can be suspended.", code="invalid_state")
        await tx.run(Q.TENANT_SET_STATUS, id=tid, status="suspended", reason=reason)
        await audit.platform_event(tx, actor, "tenant.suspended", tenant_id=str(tid), target_type="tenant",
                                   target_id=str(tid), after={"reason": reason})


async def reactivate(ctx, tenant_id: str, actor: Actor) -> None:
    tid = _tid(tenant_id)
    async with ctx.db.platform() as tx:
        tenant = await tx.one(Q.TENANT_GET, id=tid)
        if not tenant:
            raise NotFound("Workspace not found.")
        if tenant["status"] != "suspended":
            raise Conflict("Only suspended workspaces can be reactivated.", code="invalid_state")
        await tx.run(Q.TENANT_SET_STATUS, id=tid, status="active", reason=None)
        await audit.platform_event(tx, actor, "tenant.reactivated", tenant_id=str(tid), target_type="tenant", target_id=str(tid))


async def hard_delete(ctx, tenant_id: str, actor: Actor) -> dict[str, Any]:
    """Drop the tenant's indices, files, Redis keys and every database row (GDPR-style erasure)."""
    tid = _tid(tenant_id)
    async with ctx.db.platform() as tx:
        tenant = await tx.one(Q.TENANT_GET, id=tid)
        if not tenant:
            raise NotFound("Workspace not found.")
        await tx.run(Q.TENANT_SET_STATUS, id=tid, status="deleting", reason="hard delete requested")
    indices = await search_prov.delete_tenant_indices(ctx.search, tenant_id=str(tid))
    files = ctx.storage.destroy(tid)
    registry = redis_keys.persistent_registry(tid)
    keys = list(await ctx.redis.smembers(registry)) + [registry]
    redis_deleted = await ctx.redis.delete(*keys) if keys else 0
    redis_deleted += await ctx.cache.purge_prefix(redis_keys.tenant_prefix(tid))   # answer caches and vector indexes
    async with ctx.db.platform() as tx:
        await tx.run(Q.TENANT_DELETE, id=tid)
        await audit.platform_event(tx, actor, "tenant.deleted", tenant_id=str(tid), target_type="tenant", target_id=str(tid),
                                   before={"slug": tenant["slug"], "name": tenant["name"]},
                                   after={"indices": indices, "files": files, "redis_keys": redis_deleted})
    return {"indices": indices, "files": files, "redis_keys": int(redis_deleted)}


async def set_processing_policy(ctx, tenant_id: str, mode: str, profile_id: str | None, actor: Actor) -> dict:
    tid = _tid(tenant_id)
    if mode not in ("standard", "private"):
        raise ValidationFailed("Mode must be standard or private.", details={"field": "processing_mode"})
    async with ctx.db.platform() as tx:
        tenant = await tx.one(Q.TENANT_GET, id=tid)
        if not tenant:
            raise NotFound("Workspace not found.")
        if profile_id:
            profile = await tx.one(Q.PROFILE_GET, id=uuid.UUID(profile_id))
        else:
            profile = await tx.one(Q.PROFILE_DEFAULT, is_private=(mode == "private"))
        if not profile:
            raise Conflict("No suitable embedding profile exists for this mode.", code="no_embedding_profile")
        plan = await tx.one(Q.PLAN_GET, id=tenant["plan_id"])
        if mode == "private" and not plan["allows_private_processing"]:
            raise Conflict("Private processing needs a plan that includes it (Enterprise).", code="plan_not_allowed")
        if mode == "private" and not profile["is_private"]:
            raise Conflict("Private processing needs a self-hosted embedding profile.", code="profile_not_private")
        row = await tx.one(Q.TENANT_SET_PROCESSING, id=tid, mode=mode, profile_id=profile["id"])
        reindex = row["reindex_target_generation"] is not None and row["embedding_profile_id"] != tenant["embedding_profile_id"]
        job_id = None
        if reindex:
            job_id = uuid7()
            await tx.run(Q.JOB_INSERT, id=job_id, tenant_id=tid, kind="reindex_tenant",
                         params=jdump({"target_generation": row["reindex_target_generation"], "profile_id": str(profile["id"])}))
        await audit.platform_event(tx, actor, "tenant.processing_policy_changed", tenant_id=str(tid), target_type="tenant",
                                   target_id=str(tid),
                                   before={"mode": tenant["processing_mode"], "profile": str(tenant["embedding_profile_id"])},
                                   after={"mode": mode, "profile": str(profile["id"])})
    if job_id:
        ctx.enqueue("reindex_tenant", _queue="reindex", tenant_id=str(tid), job_id=str(job_id))
    return {"processing_mode": mode, "embedding_profile_id": str(profile["id"]),
            "reindex_job_id": str(job_id) if job_id else None}
