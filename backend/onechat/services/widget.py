"""The public widget: configuration, visitor sessions, streamed answers and feedback.

Trust model. The public key (oc_pk_…) is not a secret: it identifies a workspace's widget and is checked together
with the browser's Origin header against the key's allow-list. A session exchanges (key, Origin, visitor id) for a
short-lived widget token (audience onechat:widget) bound to that origin; chat and feedback need the token and the
same Origin. Server-to-server callers can forge an Origin, so the real protection against abuse is the limits:
per IP, per key, per workspace, concurrent chats per workspace, and the plan's monthly messages.

Every limit answers with a normal, localised message in the chat (not a broken stream), so a visitor on a busy
site sees "try again in a minute" in their own language.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import time
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass

from ..core import metrics, redis_keys
from ..core.errors import AppError, Forbidden, NotFound, RateLimited, Unauthenticated, ValidationFailed
from ..core.ids import request_id as new_request_id
from ..core.ids import uuid7
from ..core.origins import InvalidOrigin, normalize_origin, origin_allowed
from ..core.ratelimit import Limit
from ..core.tokens import AUD_WIDGET, TokenError
from ..core.widgetlimits import WidgetLimits
from ..db import queries_rag as R
from ..db import queries_widget as W
from ..db.jsonutil import jdump, jload
from . import branding

IP_LIMIT = Limit(limit=20, period_s=60, burst=6)          # one visitor (or one office NAT) per minute
SESSION_LIMIT = Limit(limit=30, period_s=60, burst=10)    # session starts per IP
CONFIG_TTL_S = 60
MAX_QUESTION = 1000


@dataclass(frozen=True)
class WidgetCaller:
    tenant_id: uuid.UUID
    widget_key_id: uuid.UUID
    origin: str
    visitor: str


def _limits(ctx) -> WidgetLimits:
    lim = getattr(ctx, "_widget_limits", None)
    if lim is None:
        lim = WidgetLimits(ctx.redis)
        ctx._widget_limits = lim
    return lim


def _origin(value: str | None) -> str:
    if not value:
        raise Forbidden("This widget can only be used on the sites its owner allowed.", code="origin_not_allowed")
    try:
        return normalize_origin(value)
    except InvalidOrigin:
        raise Forbidden("This widget can only be used on the sites its owner allowed.", code="origin_not_allowed") from None


def _usable(key: dict | None, origin: str) -> dict:
    if key is None or not key["is_enabled"] or key["revoked_at"] is not None:
        raise NotFound("This chat is not available.", code="widget_unavailable")
    if key["tenant_status"] != "active":
        raise NotFound("This chat is not available.", code="widget_unavailable")
    if not origin_allowed(origin, list(key["allowed_origins"] or [])):
        raise Forbidden("This widget can only be used on the sites its owner allowed.", code="origin_not_allowed")
    return key


async def key_for(ctx, public_key: str, origin_header: str | None) -> tuple[dict, str]:
    if not isinstance(public_key, str) or not public_key.startswith("oc_pk_") or len(public_key) > 40:
        raise NotFound("This chat is not available.", code="widget_unavailable")
    origin = _origin(origin_header)
    async with ctx.db.platform() as tx:
        key = await tx.one(W.WIDGET_KEY_BY_PUBLIC, public_key=public_key)
    return _usable(key, origin), origin


def visitor_hash(ctx, visitor: str | None, tenant_id) -> str:
    """Visitors send a random id kept in their browser; only a keyed hash per workspace is stored."""
    raw = (visitor or "").strip()[:64] or uuid.uuid4().hex
    return hmac.new(ctx.ip_key, f"{tenant_id}:{raw}".encode(), hashlib.sha256).hexdigest()[:32]


# ------------------------------------------------------------------------------------------- config
def public_config(data: dict, company: str) -> dict:
    """What the widget needs to draw itself. Nothing here is secret; topics and cache settings stay server-side."""
    d = branding.with_defaults(data, company)
    pal = branding.brand_palette(d["brand_color"])
    return {"bot_name": d["bot_name"], "brand_color": pal["brand"], "on_brand": pal["on_brand"],
            "link_color": pal["brand"] if pal["brand_as_text_ok"] else branding.DARK_TEXT,
            "position": d["widget"]["position"], "show_powered_by": d["widget"]["show_powered_by"],
            "logo_url": d["widget"]["logo_url"], "avatar_url": d["widget"]["avatar_url"],
            "default_language": d["default_language"], "languages": list(branding.LANGS),
            "welcome": d["welcome"], "suggestions": d["suggestions"], "ui": branding.DEFAULT_UI}


async def config_for_tenant(ctx, tenant_id) -> dict:
    ck = redis_keys.t(tenant_id, "widget", "config")
    cached = await ctx.redis.get(ck)
    if cached:
        return json.loads(cached)
    async with ctx.db.tenant(tenant_id) as tx:
        row = await tx.one(R.SETTINGS_ACTIVE_APP)
        tenant = await tx.one(R.RAG_TENANT_APP)
    cfg = public_config(jload(row["data"]) if row else {}, tenant["name"] if tenant else "")
    await ctx.redis.set(ck, json.dumps(cfg, ensure_ascii=False), ex=CONFIG_TTL_S)
    return cfg


async def get_config(ctx, public_key: str, origin_header: str | None) -> tuple[dict, str]:
    key, origin = await key_for(ctx, public_key, origin_header)
    return await config_for_tenant(ctx, key["tenant_id"]), origin


async def start_session(ctx, public_key: str, origin_header: str | None, visitor: str | None, ip: str | None) -> tuple[dict, str]:
    decision = await ctx.limiter.hit(redis_keys.p("rl", "wsess", ctx.ip_hash(ip)), SESSION_LIMIT, now_ms=_now_ms())
    if not decision.allowed:
        raise RateLimited(decision.retry_after_s)
    key, origin = await key_for(ctx, public_key, origin_header)
    tid = key["tenant_id"]
    vh = visitor_hash(ctx, visitor, tid)
    token = ctx.tokens.issue_widget(tenant_id=str(tid), widget_key_id=str(key["id"]), origin=origin, visitor=vh)
    return {"token": token, "expires_in": ctx.tokens.widget_ttl_s, "config": await config_for_tenant(ctx, tid)}, origin


def caller_from_token(ctx, authorization: str | None, origin_header: str | None) -> WidgetCaller:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise Unauthenticated("Start a chat session first.", code="widget_session_required")
    try:
        claims = ctx.tokens.verify(authorization[7:].strip(), AUD_WIDGET)
    except TokenError:
        raise Unauthenticated("The chat session expired. Start a new one.", code="widget_session_expired") from None
    origin = _origin(origin_header)
    if origin != claims.get("org"):
        raise Forbidden("This widget can only be used on the sites its owner allowed.", code="origin_not_allowed")
    try:
        return WidgetCaller(uuid.UUID(claims["tid"]), uuid.UUID(claims["wk"]), origin, str(claims["sub"]))
    except (KeyError, ValueError):
        raise Unauthenticated("The chat session expired. Start a new one.", code="widget_session_expired") from None


async def _key_state(ctx, caller: WidgetCaller) -> dict:
    async with ctx.db.platform() as tx:
        key = await tx.one(W.WIDGET_KEY_STATE, id=caller.widget_key_id)
    if key is not None and key["tenant_id"] != caller.tenant_id:
        key = None
    return _usable(key, caller.origin)


def _now_ms() -> int:
    return int(time.time() * 1000)


# ------------------------------------------------------------------------------------------- chat
def _ui_lang(lang: str | None, default: str = "bn") -> str:
    return lang if lang in branding.LANGS else default


def _notice(kind: str, lang: str, conversation_id: str | None, request_id: str) -> list[dict]:
    """A limit reply shaped like a normal answer, so the widget needs no special case to show it."""
    text = branding.DEFAULT_UI[lang][kind]
    return [{"type": "meta", "conversation_id": conversation_id, "request_id": request_id},
            {"type": "delta", "text": text},
            {"type": "done", "outcome": kind, "reply_lang": lang, "message_id": None, "notice": kind}]


async def check_rate_limits(ctx, caller: WidgetCaller, key: dict, ip: str | None) -> float | None:
    """Seconds to wait if any limit refuses, else None. Order: IP, key, workspace (cheapest refusal first)."""
    now = _now_ms()
    ip_rpm = int(getattr(ctx.settings, "widget_ip_rpm", 20) or 20)
    ip_limit = IP_LIMIT if ip_rpm == 20 else Limit(limit=ip_rpm, period_s=60, burst=max(6, ip_rpm // 3))
    checks = [(redis_keys.rate_limit_tenant_ip(caller.tenant_id, ctx.ip_hash(ip)), ip_limit)]
    key_rpm = int(key["rate_limit_rpm"] or 0)
    if key_rpm > 0:
        checks.append((redis_keys.rate_limit_widget_key(caller.tenant_id, caller.widget_key_id.hex),
                       Limit(limit=key_rpm, period_s=60, burst=max(5, key_rpm // 4))))
    plan_rpm = int(key["plan_rpm"] or 0)
    if plan_rpm > 0:
        checks.append((redis_keys.t(caller.tenant_id, "rl", "tenant"), Limit(limit=plan_rpm, period_s=60, burst=max(5, plan_rpm // 4))))
    for k, limit in checks:
        d = await ctx.limiter.hit(k, limit, now_ms=now)
        if not d.allowed:
            return d.retry_after_s
    return None


async def chat(ctx, caller: WidgetCaller, *, question: str, conversation_id: str | None, lang: str | None,
               ip: str | None) -> AsyncIterator[dict]:
    from ..cache.answer import AnswerService, Outcome
    from .knowledge import cache_setup, faq_loader, load_setup, make_pipeline, singleflight_for

    question = (question or "").strip()
    if not question or len(question) > MAX_QUESTION:
        raise ValidationFailed(f"Ask a question of 1–{MAX_QUESTION} characters.", details={"field": "question"})
    key = await _key_state(ctx, caller)
    tid = caller.tenant_id
    ui = _ui_lang(lang)
    rid = new_request_id()
    t0 = time.perf_counter()
    wait = await check_rate_limits(ctx, caller, key, ip)     # before any write, so refused requests cost nothing
    if wait is not None:
        metrics.LIMITS.inc("rate")
        raise RateLimited(wait, message=branding.DEFAULT_UI[ui]["rate_limited"])

    # Conversation: continue only the visitor's own conversation; anything else starts a new one.
    history: list[tuple[str, str]] = []
    prev_q = prev_lang = None
    conv: uuid.UUID | None = None
    if conversation_id:
        try:
            conv = uuid.UUID(conversation_id)
        except ValueError:
            conv = None
    async with ctx.db.tenant(tid) as tx:
        if conv is not None:
            row = await tx.one(W.WIDGET_CONVERSATION_GET_APP, id=conv)
            if row is None or row["visitor_hash"] != caller.visitor:
                conv = None
            else:
                rows = list(reversed(await tx.all(R.MESSAGES_RECENT_APP, conversation_id=conv, limit=8)))
                history = [(r["role"], r["content"]) for r in rows]
                last_user = next((r for r in reversed(rows) if r["role"] == "user"), None)
                last_bot = next((r for r in reversed(rows) if r["role"] == "assistant"), None)
                prev_q = last_user["content"] if last_user else None
                prev_lang = last_bot["reply_lang"] if last_bot else None
        if conv is None:
            conv = uuid7()
            await tx.run(W.WIDGET_CONVERSATION_INSERT_APP, id=conv, widget_key_id=caller.widget_key_id,
                         visitor_hash=caller.visitor, reply_lang=None)

    async def record_notice(kind: str) -> None:
        metrics.LIMITS.inc(kind)
        metrics.ANSWERS.inc("widget", kind, "false")
        async with ctx.db.tenant(tid) as tx:
            await _persist(tx, conv, question=question, answer=branding.DEFAULT_UI[ui][kind], outcome=kind, reply_lang=ui,
                           detected=None, intent=None, layer=None, sources=[], latency_ms=int((time.perf_counter() - t0) * 1000),
                           first_ms=None, usage={})

    limits = _limits(ctx)
    monthly = int(key["monthly_messages"] or 0)
    used = await limits.count_message(tid)
    if monthly > 0 and used > monthly:
        await limits.uncount_message(tid)
        await record_notice("over_quota")
        for ev in _notice("over_quota", ui, str(conv), rid):
            yield ev
        return
    if not await limits.acquire(tid, rid, int(key["max_concurrent_chats"] or 0), _now_ms()):
        await limits.uncount_message(tid)
        await record_notice("busy")
        for ev in _notice("busy", ui, str(conv), rid):
            yield ev
        return

    try:
        setup = await load_setup(ctx, tid)
        cc, policy, chain = await cache_setup(ctx, setup, enabled=True)
        out = Outcome()
        pipeline = make_pipeline(ctx, setup, request_id=rid, channel="widget", result=out.result, chain=chain)
        svc = AnswerService(ctx.cache, singleflight_for(ctx))
        yield {"type": "meta", "conversation_id": str(conv), "request_id": rid}
        first_ms: int | None = None
        async for ev in svc.answer(pipeline, setup.rag, cc, policy, question, history=history, previous_question=prev_q,
                                   previous_reply=prev_lang, debug=True, load_faqs=faq_loader(ctx, tid), outcome=out):
            kind = ev.get("type")
            if kind == "meta":
                continue                                   # our own meta was sent first
            if kind == "delta" and first_ms is None:
                first_ms = int((time.perf_counter() - t0) * 1000)
            if kind == "done":
                result = out.result
                dbg = ev.get("debug") or {}
                cached = str(out.layer is not None).lower()
                metrics.ANSWERS.inc("widget", result.outcome, cached)
                metrics.ANSWER_SECONDS.observe(time.perf_counter() - t0, "widget", cached)
                async with ctx.db.tenant(tid) as tx:
                    mid = await _persist(tx, conv, question=question, answer=result.answer, outcome=result.outcome,
                                         reply_lang=result.reply_lang, detected=(dbg.get("lang") or {}).get("detected"),
                                         intent=dbg.get("intent"), layer=out.layer, sources=result.sources,
                                         latency_ms=int((time.perf_counter() - t0) * 1000), first_ms=first_ms,
                                         usage=result.usage or {})
                yield {"type": "done", "outcome": result.outcome, "reply_lang": result.reply_lang,
                       "message_id": str(mid), "cached": out.layer is not None}
                continue
            if kind == "status":
                yield {"type": "status", "stage": ev.get("stage")}
                continue
            if kind == "error":
                yield {"type": "error", "code": ev.get("code") or "error", "message": branding.DEFAULT_UI[ui]["error"]}
                continue
            yield _public_event(ev)
    finally:
        await limits.release(tid, rid)


def _public_event(ev: dict) -> dict:
    """Strip debug and internal fields before an event reaches a visitor's browser."""
    kind = ev.get("type")
    if kind == "delta":
        return {"type": "delta", "text": ev.get("text", "")}
    if kind == "sources":
        return {"type": "sources", "items": [
            {k: s.get(k) for k in ("id", "title", "section", "page", "url", "cited") if s.get(k) is not None}
            for s in (ev.get("items") or [])]}
    return {k: v for k, v in ev.items() if k not in ("debug",)}


async def _persist(tx, conv, *, question: str, answer: str, outcome: str, reply_lang: str | None, detected: str | None,
                   intent: str | None, layer: str | None, sources: list, latency_ms: int, first_ms: int | None,
                   usage: dict, channel: str = "widget") -> uuid.UUID:
    await tx.run(W.MESSAGE_INSERT_FULL_APP, id=uuid7(), conversation_id=conv, role="user", content=question,
                 detected_lang=detected, reply_lang=reply_lang, intent=intent, outcome=outcome, cache_layer=layer,
                 sources=None, latency_ms=None, first_token_ms=None, tokens_in=0, tokens_out=0, cost_micros=0,
                 channel=channel)
    mid = uuid7()
    await tx.run(W.MESSAGE_INSERT_FULL_APP, id=mid, conversation_id=conv, role="assistant", content=answer,
                 detected_lang=None, reply_lang=reply_lang, intent=intent, outcome=outcome, cache_layer=layer,
                 sources=jdump(sources), latency_ms=latency_ms, first_token_ms=first_ms,
                 tokens_in=int(usage.get("tokens_in") or 0), tokens_out=int(usage.get("tokens_out") or 0),
                 cost_micros=int(round(float(usage.get("cost_usd_est") or 0) * 1_000_000)), channel=channel)
    await tx.run(R.CONVERSATION_TOUCH_APP, id=conv, reply_lang=reply_lang)
    return mid


async def feedback(ctx, caller: WidgetCaller, *, conversation_id: str, message_id: str, value: int, note: str | None) -> None:
    if value not in (-1, 0, 1):
        raise ValidationFailed("feedback must be -1, 0 or 1.", details={"field": "value"})
    await _key_state(ctx, caller)
    try:
        conv, mid = uuid.UUID(conversation_id), uuid.UUID(message_id)
    except (TypeError, ValueError):
        raise NotFound("Message not found.") from None
    async with ctx.db.tenant(caller.tenant_id) as tx:
        row = await tx.one(W.WIDGET_CONVERSATION_GET_APP, id=conv)
        if row is None or row["visitor_hash"] != caller.visitor:
            raise NotFound("Message not found.")
        if await tx.one(W.WIDGET_MESSAGE_FEEDBACK_APP, id=mid, conversation_id=conv, feedback=value,
                        note=(note or "").strip()[:500] or None) is None:
            raise NotFound("Message not found.")


__all__ = ["AppError", "WidgetCaller", "chat", "feedback", "get_config", "start_session", "caller_from_token"]
