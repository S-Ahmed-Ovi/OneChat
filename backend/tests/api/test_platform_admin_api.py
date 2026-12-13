"""Phase 6 API: platform analytics, searchable tenant/user tables, tenant detail usage, bulk workspace actions."""
from __future__ import annotations

import uuid

import pytest

from .conftest import bearer, register

pytestmark = [pytest.mark.stack, pytest.mark.asyncio(loop_scope="session")]


async def test_admin_routes_refuse_tenant_admins(client, world):
    h = bearer(world["A"]["token"])
    for path in ("/v1/platform/analytics", "/v1/platform/tenants", "/v1/platform/users"):
        assert (await client.get(path, headers=h)).status_code == 403
    r = await client.post("/v1/platform/tenants/bulk", headers=h, json={"action": "approve", "ids": [str(uuid.uuid4())]})
    assert r.status_code == 403


async def test_tenant_search_counts_and_detail(client, world):
    h = bearer(world["admin"])
    r = await client.get("/v1/platform/tenants", headers=h, params={"q": "alpha"})
    assert r.status_code == 200
    body = r.json()
    assert any(t["id"] == world["A"]["tenant_id"] for t in body["items"])
    assert all("alpha" in (t["name"] + t["slug"] + (t["owner_email"] or "")).lower() for t in body["items"])
    assert body["counts"].get("active", 0) >= 2
    owner = body["items"][0]["owner_email"]
    by_email = (await client.get("/v1/platform/tenants", headers=h, params={"q": owner})).json()["items"]
    assert [t["id"] for t in by_email] == [world["A"]["tenant_id"]]
    assert {"messages_30d", "last_message_at", "plan_name", "subscription_status"} <= set(body["items"][0])
    d = (await client.get(f"/v1/platform/tenants/{world['A']['tenant_id']}", headers=h)).json()
    assert {"documents", "storage_bytes", "faqs", "members", "messages_this_month", "cost_micros_this_month"} <= set(d["usage"])
    assert (await client.get("/v1/platform/tenants", headers=h, params={"status": "bogus"})).status_code == 422


async def test_pending_first_and_bulk_actions(client, world):
    h = bearer(world["admin"])
    regs = [await register(client, f"bulk-{uuid.uuid4().hex[:8]}@bulk.example", f"Bulk {i}") for i in range(3)]
    ids = [r["tenant"]["id"] for r in regs]
    items = (await client.get("/v1/platform/tenants", headers=h)).json()["items"]
    first_non_pending = next(i for i, t in enumerate(items) if t["status"] != "pending")
    assert all(t["status"] == "pending" for t in items[:first_non_pending])
    # reject needs a reason
    r = await client.post("/v1/platform/tenants/bulk", headers=h, json={"action": "reject", "ids": ids[:1]})
    assert r.status_code == 422
    r = await client.post("/v1/platform/tenants/bulk", headers=h, json={"action": "reject", "ids": ids[:1], "reason": "Test sign-up"})
    assert r.json()["succeeded"] == ids[:1]
    # approve: the rejected one fails on its own, the others succeed
    r = await client.post("/v1/platform/tenants/bulk", headers=h, json={"action": "approve", "ids": ids})
    out = r.json()
    assert sorted(out["succeeded"]) == sorted(ids[1:])
    assert [f["id"] for f in out["failed"]] == ids[:1]
    assert "message" in out["failed"][0] and "Traceback" not in out["failed"][0]["message"]
    audit = (await client.get("/v1/platform/audit", headers=h, params={"action": "tenant.approve"})).json()["items"]
    assert {a["tenant_id"] for a in audit} >= set(ids[1:])
    r = await client.post("/v1/platform/tenants/bulk", headers=h, json={"action": "approve", "ids": [str(uuid.uuid4()) for _ in range(51)]})
    assert r.status_code == 422


async def test_user_filters(client, world):
    h = bearer(world["admin"])
    admins = (await client.get("/v1/platform/users", headers=h, params={"admins": "true"})).json()["items"]
    assert admins and all(u["is_platform_admin"] for u in admins)
    owners = (await client.get("/v1/platform/users", headers=h, params={"admins": "false", "q": "alpha"})).json()["items"]
    assert owners and all(not u["is_platform_admin"] for u in owners)
    assert any(w["tenant_id"] == world["A"]["tenant_id"] for u in owners for w in u["workspaces"])
    assert (await client.get("/v1/platform/users", headers=h, params={"status": "pending"})).status_code == 422


async def test_platform_analytics_shape(client, world):
    h = bearer(world["admin"])
    r = await client.get("/v1/platform/analytics", headers=h, params={"days": 7})
    assert r.status_code == 200, r.text
    a = r.json()
    assert len(a["series"]) == 7
    assert {"answers", "cost_micros", "llm_calls", "llm_errors", "signups", "active_tenants"} <= set(a["series"][0])
    assert a["totals"]["signups"] >= 2 and a["tenants_by_status"].get("active", 0) >= 2
    assert any(p["name"] for p in a["providers"])
    for t in a["top_tenants"]:
        assert {"id", "name", "answers", "cost_micros", "monthly_messages"} <= set(t)
    assert (await client.get("/v1/platform/analytics", headers=h, params={"days": 5})).status_code == 422
