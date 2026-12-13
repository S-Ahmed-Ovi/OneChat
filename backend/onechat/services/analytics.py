"""Tenant analytics for the console overview: volume, outcomes, cache, latency, cost, top and unanswered questions.

All numbers come from the workspace's own messages (RLS), so one workspace can never see another's.
Days with no traffic are filled with zeros so charts have a continuous axis.
"""
from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta

from ..core.errors import ValidationFailed
from ..core.redact import for_tenant
from ..db import queries_widget as W

CHANNELS = ("all", "widget", "playground")


def _since(days: int) -> datetime:
    start = datetime.now(UTC).date() - timedelta(days=days - 1)
    return datetime(start.year, start.month, start.day, tzinfo=UTC)


def fill_days(rows: list[dict], days: int, today: date | None = None) -> list[dict]:
    today = today or datetime.now(UTC).date()
    by_day = {(r["day"] if isinstance(r["day"], date) else date.fromisoformat(str(r["day"]))): r for r in rows}
    out = []
    for i in range(days - 1, -1, -1):
        d = today - timedelta(days=i)
        r = by_day.get(d) or {}
        out.append({"day": d.isoformat(), "answers": int(r.get("answers") or 0), "answered": int(r.get("answered") or 0),
                    "unanswered": int(r.get("unanswered") or 0), "errors": int(r.get("errors") or 0),
                    "cache_hits": int(r.get("cache_hits") or 0), "p50_ms": r.get("p50_ms"), "p95_ms": r.get("p95_ms"),
                    "p95_first_ms": r.get("p95_first_ms"), "tokens": int(r.get("tokens") or 0),
                    "cost_micros": int(r.get("cost_micros") or 0), "thumbs_up": int(r.get("thumbs_up") or 0),
                    "thumbs_down": int(r.get("thumbs_down") or 0)})
    return out


def totals(series: list[dict]) -> dict:
    s = {k: sum(d[k] for d in series) for k in ("answers", "answered", "unanswered", "errors", "cache_hits", "tokens",
                                                 "cost_micros", "thumbs_up", "thumbs_down")}
    n = s["answers"]
    rated = s["thumbs_up"] + s["thumbs_down"]
    s["answer_rate"] = round(s["answered"] / n, 4) if n else None
    s["cache_hit_rate"] = round(s["cache_hits"] / n, 4) if n else None
    s["satisfaction"] = round(s["thumbs_up"] / rated, 4) if rated else None
    s["cost_usd"] = round(s["cost_micros"] / 1_000_000, 4)
    return s


async def overview(ctx, tenant_id, *, days: int = 30, channel: str = "all") -> dict:
    if days not in (7, 30, 90):
        raise ValidationFailed("days must be 7, 30 or 90.", details={"field": "days"})
    if channel not in CHANNELS:
        raise ValidationFailed("channel must be all, widget or playground.", details={"field": "channel"})
    since = _since(days)
    tid = uuid.UUID(str(tenant_id))
    async with ctx.db.tenant(tid) as tx:
        daily = await tx.all(W.ANALYTICS_DAILY_APP, since=since, channel=channel)
        lat = await tx.one(W.ANALYTICS_LATENCY_APP, since=since, channel=channel) or {}
        top = await tx.all(W.ANALYTICS_TOP_QUESTIONS_APP, since=since, channel=channel, limit=10)
        unanswered = await tx.all(W.ANALYTICS_UNANSWERED_APP, since=since, channel=channel, limit=20)
        langs = await tx.all(W.ANALYTICS_LANGS_APP, since=since, channel=channel)
    series = fill_days(daily, days)
    used = None
    try:
        from .widget import _limits
        used = await _limits(ctx).used(tid)
    except Exception:  # Redis down: the overview still loads, quota shows as unknown
        used = None
    return for_tenant({          # workspace users never see tokens or model cost
        "days": days, "channel": channel, "series": series, "totals": totals(series),
        "latency": {k: lat.get(k) for k in ("live_p50", "live_p95", "cached_p50", "cached_p95", "first_p95")},
        "top_questions": [{"question": r["question"], "count": int(r["n"]), "last_asked": r["last_asked"],
                           "outcome": r["usual_outcome"]} for r in top],
        "unanswered": [{"question": r["question"], "count": int(r["n"]), "last_asked": r["last_asked"],
                        "outcome": r["outcome"], "lang": r["lang"]} for r in unanswered],
        "languages": [{"lang": r["lang"], "count": int(r["n"])} for r in langs],
        "quota": {"used_this_month": used},
    })
