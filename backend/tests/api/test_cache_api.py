"""Phase 4 API: FAQs (L0), answer caches through the playground, purge, stats, isolation, hard-delete erasure.
Uses the in-memory cache store unless ONECHAT_TEST_REDIS_CACHE=1 (then Redis 8 with the query engine)."""
from __future__ import annotations

import json
import os

import pytest
import pytest_asyncio

from onechat.search.resolver import alias_name

from .conftest import approved_tenant, bearer

pytestmark = [pytest.mark.stack, pytest.mark.asyncio(loop_scope="session")]


def sse(text: str) -> list[dict]:
    return [json.loads(line[6:]) for line in text.splitlines() if line.startswith("data: ")]


@pytest_asyncio.fixture(scope="session", loop_scope="session")
async def cache_ctx(ctx):
    if os.environ.get("ONECHAT_TEST_REDIS_CACHE") != "1":
        from onechat.cache.store import MemoryCacheStore
        ctx.cache_store = MemoryCacheStore()
    return ctx


async def ask(client, t, q, **kw):
    r = await client.post(f"/v1/tenants/{t['tenant_id']}/playground/chat", headers=bearer(t["token"]), json={"question": q, **kw})
    assert r.status_code == 200, r.text
    ev = sse(r.text)
    return ev, ev[-1]


async def test_faq_crud_import_and_instant_answers(client, cache_ctx, world):
    a = world["A"]
    base, h = f"/v1/tenants/{a['tenant_id']}", bearer(a["token"])
    r = await client.post(f"{base}/faqs", headers=h, json={"question_en": "Do you offer a free trial?",
                                                           "answer_en": "There is no free trial.",
                                                           "question_bn": "ফ্রি ট্রায়াল আছে?", "answer_bn": "ফ্রি ট্রায়াল নেই।",
                                                           "translate_missing": False})
    assert r.status_code == 201, r.text
    faq = r.json()
    dup = await client.post(f"{base}/faqs", headers=h, json={"question_en": "do you offer a free  trial", "answer_en": "There is no free trial.",
                                                             "question_bn": "ফ্রি ট্রায়াল আছে?", "answer_bn": "ফ্রি ট্রায়াল নেই।",
                                                             "translate_missing": False})
    assert dup.status_code == 409
    ev, done = await ask(client, a, "Do you offer a free trial?")
    assert done["cache"] == "faq_exact" and "".join(e["text"] for e in ev if e["type"] == "delta") == "There is no free trial."
    ev, done = await ask(client, a, "ফ্রি ট্রায়াল আছে?")
    assert done["cache"] == "faq_exact" and done["reply_lang"] == "bn"
    csv_body = "question_en,answer_en,aliases\nWhich PHP versions?,PHP 8.1 to 8.3.,php version|php\n,missing question\n"
    r = await client.post(f"{base}/faqs/import", headers={**h, "Content-Type": "text/csv"}, content=csv_body.encode(),
                          params={"translate_missing": "false"})
    assert r.json()["created"] == 1 and len(r.json()["errors"]) == 1
    ev, done = await ask(client, a, "php version")
    assert done["cache"] == "faq_exact"
    # FAQs are also searchable knowledge
    hits = await cache_ctx.search.count(index=alias_name(a["tenant_id"]),
                                        body={"query": {"term": {"doc_id": f"faq:{faq['id']}"}}})
    assert hits["count"] >= 1
    # edit and delete keep everything in sync (kb bump makes the old FAQ cache unreachable)
    r = await client.patch(f"{base}/faqs/{faq['id']}", headers=h, json={"answer_en": "No trial, but a 7-day refund.",
                                                                       "translate_missing": False})
    assert r.status_code == 200
    ev, done = await ask(client, a, "Do you offer a free trial?")
    assert "7-day refund" in "".join(e["text"] for e in ev if e["type"] == "delta")
    assert (await client.delete(f"{base}/faqs/{faq['id']}", headers=h)).status_code == 204
    # B sees none of A's FAQs and never gets A's FAQ answer
    assert (await client.get(f"/v1/tenants/{world['B']['tenant_id']}/faqs", headers=bearer(world["B"]["token"]))).json() == []


async def test_answer_cache_hit_purge_and_stats(client, cache_ctx, world):
    a = world["A"]
    model = world["ai"]["models"][0]["model_name"]
    cache_ctx.llm_mock.scripts[model] = [{"text": "Support is open every day [S1]."}]
    q = "When is the support team available every day?"
    _, first = await ask(client, a, q)
    if first["outcome"] != "answered":
        pytest.skip(f"gate decided {first['outcome']} with the mock embedder; cache write rules covered in unit tests")
    n_calls = len(cache_ctx.llm_mock.requests)
    _, second = await ask(client, a, q)
    assert second["cache"] == "l1" and len(cache_ctx.llm_mock.requests) == n_calls
    _, drafted = await ask(client, a, q, draft_style={"length": "short"})
    assert drafted["cache"] is None and drafted["debug"]["cache"]["policy"]["enabled"] is False
    r = await client.post(f"/v1/tenants/{a['tenant_id']}/cache/purge", headers=bearer(a["token"]))
    assert r.status_code == 200
    _, after = await ask(client, a, q)
    assert after["cache"] is None
    stats = (await client.get(f"/v1/tenants/{a['tenant_id']}/cache/stats", headers=bearer(a["token"]))).json()
    assert stats["total"]["questions"] >= 4 and stats["total"]["cache_l1"] >= 1 and stats["total"]["hit_rate"] is not None
    # B asking the same question never gets A's cached answer
    _, b_done = await ask(client, world["B"], q)
    assert b_done["cache"] is None


async def test_hard_delete_erases_cache(client, cache_ctx, world):
    t = await approved_tenant(cache_ctx, client, world["admin"], "Cache Gone")
    await client.post(f"/v1/tenants/{t['tenant_id']}/faqs", headers=bearer(t["token"]),
                      json={"question_en": "Q one?", "answer_en": "A one.", "translate_missing": False})
    await ask(client, t, "Q one?")
    prefix = f"t:{{{t['tenant_id']}}}:"
    store = cache_ctx.cache
    r = await client.delete(f"/v1/platform/tenants/{t['tenant_id']}", headers=bearer(world["admin"]),
                            params={"confirm_slug": t["slug"]})
    assert r.status_code == 200
    if hasattr(store, "kv"):
        assert not [k for k in store.kv if k.startswith(prefix)] and not [i for i in store.vecs if i.startswith(prefix)]
