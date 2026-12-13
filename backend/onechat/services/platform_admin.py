"""Platform-admin reads and bulk actions for the admin console (Phase 6)."""
from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import TYPE_CHECKING

from ..core.errors import AppError, ValidationFailed
from ..db import queries_platform as P

if TYPE_CHECKING:
    from .audit import Actor

BULK_ACTIONS = ("approve", "reject", "suspend", "reactivate")
BULK_MAX = 50


def _since(days: int) -> datetime:
    start = datetime.now(UTC).date() - timedelta(days=days - 1)
    return datetime(start.year, start.month, start.day, tzinfo=UTC)


def merge_days(days: int, *sources: list[dict], today: date | None = None) -> list[dict]:
    """One zero-filled row per day, merging columns from several per-day result sets."""
    today = today or datetime.now(UTC).date()
    by_day: dict[date, dict] = {}
    for rows in sources:
        for r in rows:
            d = r["day"] if isinstance(r["day"], date) else date.fromisoformat(str(r["day"]))
            by_day.setdefault(d, {}).update({k: v for k, v in r.items() if k != "day"})
    keys = ("answers", "answered", "errors", "limited", "cache_hits", "active_tenants", "cost_micros", "llm_calls",
            "llm_errors", "signups")
    out = []
    for i in range(days - 1, -1, -1):
        d = today - timedelta(days=i)
        r = by_day.get(d, {})
        row = {"day": d.isoformat(), **{k: int(r.get(k) or 0) for k in keys}}
        row["p50_ms"], row["p95_ms"] = r.get("p50_ms"), r.get("p95_ms")
        out.append(row)
    return out


def summarize(series: list[dict]) -> dict:
    s = {k: sum(d[k] for d in series) for k in ("answers", "answered", "errors", "limited", "cache_hits", "cost_micros",
                                                 "llm_calls", "llm_errors", "signups")}
    n = s["answers"]
    s["answer_rate"] = round(s["answered"] / n, 4) if n else None
    s["cache_hit_rate"] = round(s["cache_hits"] / n, 4) if n else None
    s["llm_error_rate"] = round(s["llm_errors"] / s["llm_calls"], 4) if s["llm_calls"] else None
    s["cost_usd"] = round(s["cost_micros"] / 1_000_000, 4)
    s["peak_active_tenants"] = max((d["active_tenants"] for d in series), default=0)
    return s


async def analytics(ctx, *, days: int = 30, channel: str = "all") -> dict:
    if days not in (7, 30, 90):
        raise ValidationFailed("days must be 7, 30 or 90.", details={"field": "days"})
    if channel not in ("all", "widget", "playground"):
        raise ValidationFailed("channel must be all, widget or playground.", details={"field": "channel"})
    since = _since(days)
    async with ctx.db.platform() as tx:
        msgs = await tx.all(P.PLATFORM_MESSAGES_DAILY, since=since, channel=channel)
        cost = await tx.all(P.PLATFORM_COST_DAILY, since=since)
        signups = await tx.all(P.PLATFORM_SIGNUPS_DAILY, since=since)
        providers = await tx.all(P.PLATFORM_BY_PROVIDER, since=since)
        top = await tx.all(P.PLATFORM_TOP_TENANTS, since=since, limit=10)
        counts = await tx.all(P.TENANT_STATUS_COUNTS)
    series = merge_days(days, msgs, cost, signups)
    return {
        "days": days, "channel": channel, "series": series, "totals": summarize(series),
        "tenants_by_status": {r["status"]: int(r["n"]) for r in counts},
        "providers": [{"provider_id": str(r["provider_id"]), "name": r["name"], "kind": r["kind"], "calls": int(r["calls"]),
                       "errors": int(r["errors"]), "cost_micros": int(r["cost_micros"]), "tokens_in": int(r["tokens_in"]),
                       "tokens_out": int(r["tokens_out"]), "p95_ms": r["p95_ms"]} for r in providers],
        "top_tenants": [{"id": str(r["id"]), "name": r["name"], "slug": r["slug"], "status": r["status"], "plan_code": r["plan_code"],
                         "monthly_messages": int(r["monthly_messages"]), "answers": int(r["answers"]),
                         "answered": int(r["answered"]), "cache_hits": int(r["cache_hits"]),
                         "cost_micros": int(r["cost_micros"])} for r in top],
    }


async def bulk(ctx, action: str, ids: list[str], reason: str, actor: Actor) -> dict:
    """Run one action on many workspaces. Each id succeeds or fails on its own; the response lists both."""
    from . import tenants

    if action not in BULK_ACTIONS:
        raise ValidationFailed("Unknown action.", details={"field": "action"})
    ids = list(dict.fromkeys(ids))
    if not ids or len(ids) > BULK_MAX:
        raise ValidationFailed(f"Choose between 1 and {BULK_MAX} workspaces.", details={"field": "ids"})
    if action in ("reject", "suspend") and not reason.strip():
        raise ValidationFailed("Give a reason; it is sent to the workspace owner.", details={"field": "reason"})
    done: list[str] = []
    failed: list[dict] = []
    for tid in ids:
        try:
            if action == "approve":
                await tenants.approve(ctx, tid, actor)
            elif action == "reject":
                await tenants.reject(ctx, tid, reason, actor)
            elif action == "suspend":
                await tenants.suspend(ctx, tid, reason, actor)
            else:
                await tenants.reactivate(ctx, tid, actor)
            done.append(tid)
        except AppError as exc:          # expected refusals (wrong state, not found) are reported per id
            failed.append({"id": tid, "code": exc.code, "message": exc.message})
    return {"action": action, "succeeded": done, "failed": failed}
