"""Public endpoints used by the landing page: plans and the optional demo key."""
from __future__ import annotations

import pytest

pytestmark = [pytest.mark.stack, pytest.mark.asyncio(loop_scope="session")]


async def test_public_plans_show_limits_and_price_only(client):
    r = await client.get("/v1/public/plans")
    assert r.status_code == 200
    plans = r.json()
    assert {p["code"] for p in plans} >= {"free", "starter", "growth"}
    for p in plans:
        assert set(p) == {"code", "name", "monthly_messages", "max_documents", "max_storage_bytes", "max_web_sources",
                          "max_concurrent_chats", "allows_private_processing", "price_minor", "currency"}
    assert [p["monthly_messages"] for p in plans] == sorted(p["monthly_messages"] for p in plans)


async def test_public_site_only_returns_a_public_widget_key(client, ctx):
    before = ctx.settings.demo_widget_key
    try:
        object.__setattr__(ctx.settings, "demo_widget_key", "")
        assert (await client.get("/v1/public/site")).json() == {"demo_widget_key": None}
        object.__setattr__(ctx.settings, "demo_widget_key", "not-a-public-key")
        assert (await client.get("/v1/public/site")).json() == {"demo_widget_key": None}
        object.__setattr__(ctx.settings, "demo_widget_key", "oc_pk_demo123")
        assert (await client.get("/v1/public/site")).json() == {"demo_widget_key": "oc_pk_demo123"}
    finally:
        object.__setattr__(ctx.settings, "demo_widget_key", before)
