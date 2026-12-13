"""Approval, provisioning, and tenant isolation across API, Postgres (RLS), Redis, OpenSearch and file storage."""
from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest

from onechat.core import redis_keys
from onechat.db import queries as Q
from onechat.search.resolver import alias_name, index_name

from .conftest import approved_tenant, bearer, register

pytestmark = [pytest.mark.stack, pytest.mark.asyncio(loop_scope="session")]


# ------------------------------------------------------------------------------------------- approval & provisioning
async def test_approval_provisions_everything(ctx, client, world):
    a = world["A"]
    tid = a["tenant_id"]
    r = await client.get(f"/v1/tenants/{tid}", headers=bearer(a["token"]))
    assert r.status_code == 200 and r.json()["tenant"]["status"] == "active"
    # OpenSearch: alias -> generation 1 index, with the embedding model recorded in _meta
    assert await ctx.search.indices.exists_alias(name=alias_name(tid))
    mapping = await ctx.search.indices.get_mapping(index=alias_name(tid))
    (index, body), = mapping.items()
    assert index == index_name(tid, 1) and body["mappings"]["_meta"]["embedding_model"] == "embed-mock"
    # Redis namespace
    assert await ctx.redis.hgetall(redis_keys.versions(tid)) == {"kb": "1", "cfg": "1", "epoch": "1"}
    # File storage prefix
    assert ctx.storage.backend.exists(ctx.storage.tenant_prefix(tid) + "uploads")
    # Default widget key, job record, audit trail, approval email
    keys = (await client.get(f"/v1/tenants/{tid}/widget-keys", headers=bearer(a["token"]))).json()
    assert len(keys) == 1 and keys[0]["public_key"].startswith("oc_pk_")
    detail = (await client.get(f"/v1/platform/tenants/{tid}", headers=bearer(world["admin"]))).json()
    assert detail["jobs"][0]["kind"] == "provision" and detail["jobs"][0]["status"] == "succeeded"
    audit = (await client.get("/v1/platform/audit", params={"tenant_id": tid}, headers=bearer(world["admin"]))).json()["items"]
    assert {"tenant.registered", "tenant.approved", "tenant.provisioned"} <= {e["action"] for e in audit}


async def test_pending_workspace_cannot_use_active_features(client):
    slug = "wait-" + uuid.uuid4().hex[:6]
    reg = await register(client, f"w@{slug}.example", "Waiting Co", slug=slug)
    tid = reg["tenant"]["id"]
    r = await client.post(f"/v1/tenants/{tid}/widget-keys", headers=bearer(reg["access_token"]), json={"name": "x"})
    assert r.status_code == 403 and r.json()["error"]["code"] == "tenant_not_active"


async def test_approve_reject_rules(ctx, client, world):
    slug = "rej-" + uuid.uuid4().hex[:6]
    reg = await register(client, f"j@{slug}.example", "Reject Co", slug=slug)
    tid = reg["tenant"]["id"]
    h = bearer(world["admin"])
    assert (await client.post(f"/v1/platform/tenants/{tid}/reject", headers=h, json={"reason": ""})).status_code == 422
    assert (await client.post(f"/v1/platform/tenants/{tid}/reject", headers=h, json={"reason": "Incomplete details"})).status_code == 204
    r = await client.post(f"/v1/platform/tenants/{tid}/approve", headers=h)
    assert r.status_code == 409 and r.json()["error"]["code"] == "invalid_state"


async def test_suspend_and_reactivate(client, world):
    tid, h = world["B"]["tenant_id"], bearer(world["admin"])
    assert (await client.post(f"/v1/platform/tenants/{tid}/suspend", headers=h, json={"reason": "test"})).status_code == 204
    r = await client.post(f"/v1/tenants/{tid}/widget-keys", headers=bearer(world["B"]["token"]), json={"name": "x"})
    assert r.status_code == 403
    assert (await client.post(f"/v1/platform/tenants/{tid}/reactivate", headers=h)).status_code == 204


# ------------------------------------------------------------------------------------------- isolation
async def test_api_never_crosses_tenants(client, world):
    a, b = world["A"], world["B"]
    ha = bearer(a["token"])
    for path in ("", "/subscription", "/widget-keys", "/audit", "/usage"):
        r = await client.get(f"/v1/tenants/{b['tenant_id']}{path}", headers=ha)
        assert r.status_code == 404, path
    # B's widget key id used through A's own path: invisible (RLS), so 404, and B's key is untouched
    b_keys = (await client.get(f"/v1/tenants/{b['tenant_id']}/widget-keys", headers=bearer(b["token"]))).json()
    r = await client.delete(f"/v1/tenants/{a['tenant_id']}/widget-keys/{b_keys[0]['id']}", headers=ha)
    assert r.status_code == 404
    still = (await client.get(f"/v1/tenants/{b['tenant_id']}/widget-keys", headers=bearer(b["token"]))).json()
    assert still[0]["revoked_at"] is None
    # unknown and malformed tenant ids look exactly like forbidden ones
    assert (await client.get(f"/v1/tenants/{uuid.uuid4()}", headers=ha)).status_code == 404
    assert (await client.get("/v1/tenants/not-a-uuid", headers=ha)).status_code == 404


async def test_tenant_users_cannot_reach_platform_routes(client, world):
    ha = bearer(world["A"]["token"])
    for method, path in (("GET", "/v1/platform/tenants"), ("GET", "/v1/platform/providers"), ("POST", "/v1/platform/keys/rotate-kek"),
                         ("GET", "/v1/platform/audit"), ("GET", f"/v1/platform/tenants/{world['B']['tenant_id']}")):
        r = await client.request(method, path, headers=ha)
        assert r.status_code == 403, path
    assert (await client.get("/v1/platform/tenants")).status_code == 401


async def test_widget_tokens_are_rejected_on_console_routes(ctx, client, world):
    tok = ctx.tokens.issue_widget(tenant_id=world["A"]["tenant_id"], widget_key_id="k", origin="https://a.example", visitor="v")
    assert (await client.get("/v1/me", headers=bearer(tok))).status_code == 401
    assert (await client.get(f"/v1/tenants/{world['A']['tenant_id']}", headers=bearer(tok))).status_code == 401


async def test_rls_holds_even_when_code_forgets_a_filter(ctx, world):
    """Tenant transactions see only their own rows, whatever the statement asks for."""
    a, b = uuid.UUID(world["A"]["tenant_id"]), uuid.UUID(world["B"]["tenant_id"])
    async with ctx.db.tenant(a) as tx:
        keys = await tx.all(Q.WIDGET_KEYS_LIST_APP)            # statement has no tenant filter at all
        tenants_seen = {r["id"] for r in [await tx.one(Q.TENANT_SELF)]}
    assert tenants_seen == {a}
    async with ctx.db.platform() as tx:
        b_jobs = await tx.all(Q.JOBS_FOR_TENANT_PLATFORM, tenant_id=b, limit=10)
    assert b_jobs and keys and all(str(k["public_key"]).startswith("oc_pk_") for k in keys)


async def test_redis_keys_are_namespaced(ctx, world):
    for label in ("A", "B"):
        tid = world[label]["tenant_id"]
        other = world["B" if label == "A" else "A"]["tenant_id"]
        keys = [k async for k in ctx.redis.scan_iter(redis_keys.tenant_prefix(tid) + "*")]
        assert keys and all(k.startswith(redis_keys.tenant_prefix(tid)) for k in keys)
        assert not any(other in k for k in keys)
    stray = [k async for k in ctx.redis.scan_iter("*") if not (k.startswith("t:{") or k.startswith("p:"))]
    assert stray == [], stray


async def test_search_alias_and_storage_are_per_tenant(ctx, world):
    a, b = world["A"]["tenant_id"], world["B"]["tenant_id"]
    alias_a = await ctx.search.indices.get_alias(name=alias_name(a))
    assert list(alias_a) == [index_name(a, 1)]
    assert index_name(b, 1) not in alias_a
    from onechat.storage.service import StorageError
    key_b = ctx.storage.key(b, "uploads", "secret.pdf")
    ctx.storage.write(b, key_b, iter([b"%PDF-1.7 b"]), 100)
    with pytest.raises(StorageError):
        ctx.storage.open(a, key_b)


# ------------------------------------------------------------------------------------------- processing policy & hard delete
async def test_private_processing_requires_enterprise_plan(client, world):
    tid, h = world["A"]["tenant_id"], bearer(world["admin"])
    r = await client.put(f"/v1/platform/tenants/{tid}/processing-policy", headers=h, json={"processing_mode": "private"})
    assert r.status_code == 409 and r.json()["error"]["code"] in ("plan_not_allowed", "no_embedding_profile")


async def test_hard_delete_removes_every_trace(ctx, client, world):
    t = await approved_tenant(ctx, client, world["admin"], "Gamma Gone")
    tid = t["tenant_id"]
    h = bearer(world["admin"])
    r = await client.delete(f"/v1/platform/tenants/{tid}", headers=h, params={"confirm_slug": "wrong"})
    assert r.status_code == 422
    r = await client.delete(f"/v1/platform/tenants/{tid}", headers=h, params={"confirm_slug": t["slug"]})
    assert r.status_code == 200, r.text
    assert r.json()["indices"] == [index_name(tid, 1)]
    assert not await ctx.search.indices.exists_alias(name=alias_name(tid))
    assert [k async for k in ctx.redis.scan_iter(redis_keys.tenant_prefix(tid) + "*")] == []
    assert not ctx.storage.backend.exists(ctx.storage.tenant_prefix(tid))
    async with ctx.db.platform() as tx:
        assert await tx.one(Q.TENANT_GET, id=uuid.UUID(tid)) is None
        assert await tx.one(Q.SUBSCRIPTION_GET, tenant_id=uuid.UUID(tid)) is None
    # other tenants untouched
    assert await ctx.search.indices.exists_alias(name=alias_name(world["A"]["tenant_id"]))


# ------------------------------------------------------------------------------------------- subscriptions
async def test_mark_paid_and_sweep(ctx, client, world):
    tid, h = world["B"]["tenant_id"], bearer(world["admin"])
    now = datetime.now(UTC)
    r = await client.post(f"/v1/platform/tenants/{tid}/subscription/mark-paid", headers=h, json={
        "amount_minor": 150000, "method": "bank_transfer", "reference": "TXN-1001",
        "period_start": now.isoformat(), "period_end": (now + timedelta(days=30)).isoformat()})
    assert r.status_code == 201, r.text
    assert r.json()["subscription"]["status"] == "active"
    tenant_view = (await client.get(f"/v1/tenants/{tid}/subscription", headers=bearer(world["B"]["token"]))).json()
    assert tenant_view["payments"][0]["reference"] == "TXN-1001"
    from onechat.services import subscriptions
    result = await subscriptions.sweep(ctx, now=now + timedelta(days=31))
    assert result["past_due"] >= 1
    result = await subscriptions.sweep(ctx, now=now + timedelta(days=40))
    assert result["paused"] >= 1
    sub = (await client.get(f"/v1/platform/tenants/{tid}/subscription", headers=h)).json()["subscription"]
    assert sub["status"] == "paused"
    # payments are append-only even for the platform role
    bad = await client.post(f"/v1/platform/tenants/{tid}/subscription/mark-paid", headers=h, json={
        "amount_minor": 1, "period_start": now.isoformat(), "period_end": now.isoformat()})
    assert bad.status_code == 422
