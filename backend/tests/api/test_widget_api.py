"""Phase 5 API: the public widget (config, session, chat, feedback, per-key CORS, limits) and the console's settings,
brand images, embed snippet and analytics. Answers come from FAQs so they are deterministic without a real model."""
from __future__ import annotations

import io
import json
import time
import uuid

import pytest
import pytest_asyncio

from .conftest import approved_tenant, bearer

pytestmark = [pytest.mark.stack, pytest.mark.asyncio(loop_scope="session")]

SITE = "https://shop.acme.example"
OTHER = "https://evil.example"


def sse(text: str) -> list[dict]:
    return [json.loads(line[6:]) for line in text.splitlines() if line.startswith("data: ")]


@pytest_asyncio.fixture(scope="session", loop_scope="session")
async def wctx(ctx):
    from onechat.cache.store import MemoryCacheStore
    ctx.cache_store = ctx.cache_store or MemoryCacheStore()
    return ctx


async def _clear_tenant_limits(ctx, tid: str) -> None:
    keys = [k async for k in ctx.redis.scan_iter(f"t:{{{tid}}}:rl:*")]
    keys += [k async for k in ctx.redis.scan_iter("p:rl:*")]
    if keys:
        await ctx.redis.delete(*keys)


@pytest_asyncio.fixture(scope="session", loop_scope="session")
async def site(wctx, client, world):
    """Tenant A with a widget key for SITE and one FAQ answer."""
    a = world["A"]
    base, h = f"/v1/tenants/{a['tenant_id']}", bearer(a["token"])
    r = await client.post(f"{base}/widget-keys", headers=h, json={"name": "Shop", "allowed_origins": [SITE]})
    assert r.status_code == 201, r.text
    key = r.json()
    r = await client.post(f"{base}/faqs", headers=h, json={
        "question_en": "What are your support hours?", "answer_en": "We answer every day from 9 to 9.",
        "question_bn": "সাপোর্ট কখন খোলা?", "answer_bn": "প্রতিদিন সকাল ৯টা থেকে রাত ৯টা।", "translate_missing": False})
    assert r.status_code in (201, 409), r.text
    return {"tenant": a, "key": key, "base": base, "h": h}


async def session(client, key: str, origin: str = SITE, visitor: str = "v-1") -> dict:
    r = await client.post("/v1/widget/session", headers={"Origin": origin}, json={"key": key, "visitor": visitor})
    assert r.status_code == 200, r.text
    return r.json()


async def chat(client, token: str, question: str, origin: str = SITE, **kw):
    return await client.post("/v1/widget/chat", headers={"Origin": origin, **bearer(token)},
                             json={"question": question, **kw})


# ------------------------------------------------------------------------------------------- origin checks + CORS
async def test_config_only_for_allowed_origins(client, site):
    pk = site["key"]["public_key"]
    r = await client.get("/v1/widget/config", params={"key": pk}, headers={"Origin": SITE})
    assert r.status_code == 200
    assert r.headers["access-control-allow-origin"] == SITE
    cfg = r.json()
    assert {"bot_name", "brand_color", "on_brand", "welcome", "ui"} <= set(cfg) and "topics" not in cfg
    r = await client.get("/v1/widget/config", params={"key": pk}, headers={"Origin": OTHER})
    assert r.status_code == 403 and r.json()["error"]["code"] == "origin_not_allowed"
    assert "access-control-allow-origin" not in r.headers
    r = await client.get("/v1/widget/config", params={"key": pk})
    assert r.status_code == 403
    r = await client.get("/v1/widget/config", params={"key": "oc_pk_" + "x" * 24}, headers={"Origin": SITE})
    assert r.status_code == 404 and r.json()["error"]["code"] == "widget_unavailable"


async def test_same_origin_page_without_origin_header(client, wctx, site):
    """OneChat's own landing page: browsers send no Origin on same-origin GETs, only Sec-Fetch-Site."""
    from urllib.parse import urlsplit
    u = urlsplit(wctx.settings.public_base_url)
    own = f"{u.scheme}://{u.netloc}"
    base, h = site["base"], site["h"]
    k = (await client.post(f"{base}/widget-keys", headers=h, json={"name": "Landing", "allowed_origins": [own]})).json()
    r = await client.get("/v1/widget/config", params={"key": k["public_key"]}, headers={"Sec-Fetch-Site": "same-origin"})
    assert r.status_code == 200, r.text
    # cross-site requests still need their Origin on the list, and a key without our own origin is refused
    r = await client.get("/v1/widget/config", params={"key": site["key"]["public_key"]}, headers={"Sec-Fetch-Site": "same-origin"})
    assert r.status_code == 403
    r = await client.get("/v1/widget/config", params={"key": k["public_key"]}, headers={"Sec-Fetch-Site": "cross-site"})
    assert r.status_code == 403
    assert (await client.delete(f"{base}/widget-keys/{k['id']}", headers=h)).status_code == 204


async def test_preflight_echoes_well_formed_origins_only(client):
    r = await client.options("/v1/widget/chat", headers={"Origin": SITE, "Access-Control-Request-Method": "POST",
                                                          "Access-Control-Request-Headers": "authorization,content-type"})
    assert r.status_code == 204 and r.headers["access-control-allow-origin"] == SITE
    assert "Authorization" in r.headers["access-control-allow-headers"]
    r = await client.options("/v1/widget/chat", headers={"Origin": "javascript:alert(1)"})
    assert r.status_code == 400 and "access-control-allow-origin" not in r.headers


async def test_console_cors_untouched(client):
    r = await client.options("/v1/auth/login", headers={"Origin": OTHER, "Access-Control-Request-Method": "POST"})
    assert r.headers.get("access-control-allow-origin") != OTHER


# ------------------------------------------------------------------------------------------- chat
async def test_chat_streams_persists_and_reports(client, wctx, site):
    s = await session(client, site["key"]["public_key"])
    assert s["expires_in"] > 0 and s["config"]["bot_name"]
    r = await chat(client, s["token"], "What are your support hours?", lang="en")
    assert r.status_code == 200, r.text
    assert r.headers["access-control-allow-origin"] == SITE
    ev = sse(r.text)
    assert ev[0]["type"] == "meta" and ev[-1]["type"] == "done"
    assert "".join(e["text"] for e in ev if e["type"] == "delta") == "We answer every day from 9 to 9."
    assert ev[-1]["cached"] is True and ev[-1]["message_id"]
    assert not any("debug" in e for e in ev)
    conv = ev[0]["conversation_id"]
    # Follow-up keeps the conversation; Bangla question answered from the Bangla FAQ
    ev2 = sse((await chat(client, s["token"], "সাপোর্ট কখন খোলা?", conversation_id=conv)).text)
    assert ev2[0]["conversation_id"] == conv and ev2[-1]["reply_lang"] == "bn"
    # Feedback from the same visitor
    r = await client.post("/v1/widget/feedback", headers={"Origin": SITE, **bearer(s["token"])},
                          json={"conversation_id": conv, "message_id": ev[-1]["message_id"], "value": 1})
    assert r.status_code == 204
    # Analytics shows it as a widget answer with latency
    an = (await client.get(f"{site['base']}/analytics", headers=site["h"], params={"days": 7, "channel": "widget"})).json()
    assert an["totals"]["answers"] >= 2 and an["totals"]["thumbs_up"] >= 1 and an["totals"]["cache_hits"] >= 2
    assert an["series"][-1]["p50_ms"] is not None
    assert any(q["question"] == "what are your support hours?" for q in an["top_questions"])


async def test_token_is_bound_to_origin_visitor_and_tenant(client, wctx, site, world):
    s1 = await session(client, site["key"]["public_key"], visitor="alice")
    r = await chat(client, s1["token"], "What are your support hours?", origin=OTHER)
    assert r.status_code == 403
    ev = sse((await chat(client, s1["token"], "What are your support hours?")).text)
    conv, mid = ev[0]["conversation_id"], ev[-1]["message_id"]
    # Another visitor cannot continue or rate Alice's conversation
    s2 = await session(client, site["key"]["public_key"], visitor="mallory")
    ev2 = sse((await chat(client, s2["token"], "What are your support hours?", conversation_id=conv)).text)
    assert ev2[0]["conversation_id"] != conv
    r = await client.post("/v1/widget/feedback", headers={"Origin": SITE, **bearer(s2["token"])},
                          json={"conversation_id": conv, "message_id": mid, "value": -1})
    assert r.status_code == 404
    # Tenant B's analytics never include A's widget traffic
    b = world["B"]
    an = (await client.get(f"/v1/tenants/{b['tenant_id']}/analytics", headers=bearer(b["token"]),
                           params={"days": 7})).json()
    assert all("support hours" not in q["question"] for q in an["top_questions"])
    # A console token is not a widget token, and a widget token is not a console token
    r = await chat(client, site["tenant"]["token"], "hello")
    assert r.status_code == 401 and r.headers["access-control-allow-origin"] == SITE
    r = await client.get(f"{site['base']}/settings", headers=bearer(s1["token"]))
    assert r.status_code == 401


async def test_revoked_key_stops_existing_sessions(client, wctx, site):
    base, h = site["base"], site["h"]
    k = (await client.post(f"{base}/widget-keys", headers=h, json={"name": "Temp", "allowed_origins": [SITE]})).json()
    s = await session(client, k["public_key"])
    assert (await client.delete(f"{base}/widget-keys/{k['id']}", headers=h)).status_code == 204
    r = await chat(client, s["token"], "What are your support hours?")
    assert r.status_code == 404 and r.json()["error"]["code"] == "widget_unavailable"
    r = await client.post("/v1/widget/session", headers={"Origin": SITE}, json={"key": k["public_key"]})
    assert r.status_code == 404


async def test_over_quota_and_busy_answer_in_language(client, wctx, site):
    from onechat.core import redis_keys
    from onechat.core.widgetlimits import month_key
    tid = site["tenant"]["tenant_id"]
    s = await session(client, site["key"]["public_key"])
    from onechat.db import queries_widget as W
    async with wctx.db.platform() as tx:
        monthly = (await tx.one(W.WIDGET_KEY_BY_PUBLIC, public_key=site["key"]["public_key"]))["monthly_messages"]
    qk = redis_keys.quota(tid, month_key())
    old = await wctx.redis.get(qk)
    await wctx.redis.set(qk, monthly)
    try:
        ev = sse((await chat(client, s["token"], "What are your support hours?", lang="bn")).text)
        assert ev[-1]["outcome"] == "over_quota"
        assert ev[1]["text"].startswith("এই সহকারী")
    finally:
        await wctx.redis.set(qk, old or 0)
    # every concurrency slot taken → busy notice
    ck = redis_keys.t(tid, "conc")
    now = int(time.time() * 1000)
    await wctx.redis.zadd(ck, {f"fake-{i}": now for i in range(200)})
    try:
        ev = sse((await chat(client, s["token"], "What are your support hours?", lang="en")).text)
        assert ev[-1]["outcome"] == "busy" and "Many people" in ev[1]["text"]
    finally:
        await wctx.redis.delete(ck)
    an = (await client.get(f"{site['base']}/analytics", headers=site["h"], params={"days": 7})).json()
    assert an["totals"]["errors"] >= 2


async def test_ip_rate_limit_is_readable_by_the_widget(client, wctx, site):
    tid = site["tenant"]["tenant_id"]
    await _clear_tenant_limits(wctx, tid)
    s = await session(client, site["key"]["public_key"])
    statuses = []
    for _ in range(30):
        r = await chat(client, s["token"], "What are your support hours?")
        statuses.append(r.status_code)
        if r.status_code == 429:
            assert int(r.headers["retry-after"]) >= 1
            assert r.headers["access-control-allow-origin"] == SITE
            break
    assert 429 in statuses
    await _clear_tenant_limits(wctx, tid)


# ------------------------------------------------------------------------------------------- settings
async def test_settings_versions_conflicts_and_widget_config(client, wctx, site):
    base, h = site["base"], site["h"]
    cur = (await client.get(f"{base}/settings", headers=h)).json()
    assert cur["palette"]["on_brand_contrast"] >= 4.5
    data = {**cur["data"], "bot_name": "Acme Cloud Help", "brand_color": "#FACC15",
            "suggestions": {"en": ["What are your support hours?"], "bn": []}}
    r = await client.put(f"{base}/settings", headers=h, json={"data": data, "expected_version": cur["version"]})
    assert r.status_code == 200, r.text
    saved = r.json()
    assert saved["version"] == cur["version"] + 1 and saved["palette"]["on_brand"] != "#FFFFFF"
    r = await client.put(f"{base}/settings", headers=h, json={"data": data, "expected_version": cur["version"]})
    assert r.status_code == 409 and r.json()["error"]["code"] == "settings_changed"
    cfg = (await client.get("/v1/widget/config", params={"key": site["key"]["public_key"]}, headers={"Origin": SITE})).json()
    assert cfg["bot_name"] == "Acme Cloud Help" and cfg["suggestions"]["en"] == ["What are your support hours?"]
    bad = {**data, "welcome": {"en": "<img src=x onerror=alert(1)>", "bn": ""}}
    r = await client.put(f"{base}/settings", headers=h, json={"data": bad})
    assert r.status_code == 422 and r.json()["error"]["details"]["field"] == "welcome.en"
    assert len((await client.get(f"{base}/settings", headers=h)).json()["history"]) >= 2


async def test_brand_images_and_snippet(client, wctx, site):
    from PIL import Image
    base, h = site["base"], site["h"]
    buf = io.BytesIO()
    Image.new("RGB", (800, 400), (168, 21, 106)).save(buf, format="JPEG")
    r = await client.post(f"{base}/settings/images/logo", headers={**h, "Content-Type": "application/octet-stream"},
                          content=buf.getvalue())
    assert r.status_code == 200, r.text
    url = r.json()["url"]
    assert url.startswith("http://testserver/assets/brand/") and url.endswith(".png")
    r = await client.post(f"{base}/settings/images/logo", headers=h, content=b"GIF89a" + b"0" * 100)
    assert r.status_code == 422
    r = await client.post(f"{base}/settings/images/banner", headers=h, content=buf.getvalue())
    assert r.status_code == 404
    sn = (await client.get(f"{base}/widget-keys/{site['key']['id']}/snippet", headers=h)).json()
    assert site["key"]["public_key"] in sn["html"] and "<script" in sn["html"]
    assert (await client.get(f"{base}/widget-keys/{uuid.uuid4()}/snippet", headers=h)).status_code == 404


async def test_other_tenant_cannot_use_settings_or_analytics(client, wctx, site, world):
    b = bearer(world["B"]["token"])
    assert (await client.get(f"{site['base']}/settings", headers=b)).status_code in (403, 404)
    assert (await client.get(f"{site['base']}/analytics", headers=b)).status_code in (403, 404)


async def test_new_tenant_has_empty_analytics(client, wctx, world):
    t = await approved_tenant(wctx, client, world["admin"], "Quiet Shop")
    an = (await client.get(f"/v1/tenants/{t['tenant_id']}/analytics", headers=bearer(t["token"]), params={"days": 7})).json()
    assert len(an["series"]) == 7 and an["totals"]["answers"] == 0 and an["totals"]["answer_rate"] is None


async def test_workspace_routes_hide_model_tokens_and_cost(client, wctx, site, world):
    """Every workspace-scoped response that used to carry usage numbers: none may name the model or show tokens/cost."""
    base, h = site["base"], site["h"]
    model = world["ai"]["models"][0]["model_name"]
    wctx.llm_mock.scripts[model] = [{"text": "Hello."}]
    bodies = []
    for method, path, kw in [("get", "/analytics", {"params": {"days": 7}}), ("get", "/usage", {}), ("get", "/subscription", {}),
                             ("get", "/cache/stats", {}), ("get", "/audit", {}),
                             ("post", "/llm/test", {"json": {"message": "Hi"}}),
                             ("post", "/playground/chat", {"json": {"question": "What are your support hours?", "use_cache": False}})]:
        r = await getattr(client, method)(f"{base}{path}", headers=h, **kw)
        assert r.status_code == 200, (path, r.text)
        bodies.append((path, r.text))
    for path, text in bodies:
        for hidden in ('"tokens_in"', '"tokens_out"', '"tokens"', '"cost_micros"', '"cost_usd"', '"cost_usd_est"', '"model_id"',
                       '"embedding_model"', '"saved_tokens"', "embed-mock", model):
            assert hidden not in text, (path, hidden)
