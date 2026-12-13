"""Cache metrics: live per-day counters in Redis (3-day TTL), copied hourly into usage_daily for history.

Counter names written by onechat/cache/answer.py: questions, lookups, bypass, misses, fallbacks, hit_faq_exact,
hit_faq_semantic, hit_l1, hit_l2, l3_hits, l4_hits, l4_misses, saved_tokens, saved_cost_micros, tokens_in,
tokens_out, cost_micros.
"""
from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta

from ..cache import keys as K
from ..db import queries_cache as QC


def _row(m: dict) -> dict:
    l0 = m.get("hit_faq_exact", 0) + m.get("hit_faq_semantic", 0)
    return {"questions": m.get("questions", 0), "fallbacks": m.get("fallbacks", 0), "cache_l0": l0,
            "cache_l1": m.get("hit_l1", 0), "cache_l2": m.get("hit_l2", 0), "cache_l3": m.get("l3_hits", 0),
            "cache_lookups": m.get("lookups", 0), "saved_tokens": m.get("saved_tokens", 0),
            "saved_cost_micros": m.get("saved_cost_micros", 0)}


def summarize(rows: list[dict]) -> dict:
    tot = {k: sum(int(r.get(k) or 0) for r in rows) for k in
           ("questions", "fallbacks", "cache_l0", "cache_l1", "cache_l2", "cache_l3", "cache_lookups", "saved_tokens",
            "saved_cost_micros")}
    hits = tot["cache_l0"] + tot["cache_l1"] + tot["cache_l2"]
    lookups = tot["cache_lookups"] or 0
    return {**tot, "answer_hits": hits,
            "hit_rate": round(hits / lookups, 4) if lookups else None,
            "hit_rate_by_layer": {k: round(tot[f"cache_{k}"] / lookups, 4) if lookups else None for k in ("l0", "l1", "l2")},
            "retrieval_cache_rate": round(tot["cache_l3"] / max(1, lookups - hits), 4) if lookups > hits else None,
            "saved_cost_usd": round(tot["saved_cost_micros"] / 1_000_000, 4)}


async def stats(ctx, tenant_id, days: int = 7) -> dict:
    tid = uuid.UUID(str(tenant_id))
    days = max(1, min(days, 90))
    today = datetime.now(UTC).date()
    since = today - timedelta(days=days - 1)
    async with ctx.db.tenant(tid) as tx:
        stored = {r["day"]: dict(r) for r in await tx.all(QC.USAGE_DAILY_CACHE_APP, since=since)}
    out = []
    for i in range(days):
        d: date = since + timedelta(days=i)
        live = await ctx.cache.hgetall(K.metrics_key(tid, d.strftime("%Y%m%d")))
        row = _row(live) if live else {k: v for k, v in stored.get(d, {}).items() if k != "day"} or _row({})
        out.append({"day": d.isoformat(), **row})
    return {"days": out, "total": summarize(out)}


async def flush(ctx) -> dict:
    """Beat task (hourly): copy today's and yesterday's counters of every active workspace into usage_daily."""
    today = datetime.now(UTC).date()
    async with ctx.db.platform() as tx:
        tenants = [r["id"] for r in await tx.all(QC.ACTIVE_TENANT_IDS)]
    n = 0
    for tid in tenants:
        for d in (today - timedelta(days=1), today):
            m = await ctx.cache.hgetall(K.metrics_key(tid, d.strftime("%Y%m%d")))
            if not m:
                continue
            async with ctx.db.platform() as tx:
                await tx.run(QC.USAGE_DAILY_CACHE_UPSERT, tenant_id=tid, day=d, **_row(m))
            n += 1
    return {"rows": n}
