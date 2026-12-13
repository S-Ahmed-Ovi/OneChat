"""Subscriptions without payment processing (v1): status/period fields, manual "mark as paid", nightly sweep."""
from __future__ import annotations

import uuid
from datetime import UTC, datetime

from ..core.errors import NotFound, ValidationFailed
from ..core.ids import uuid7
from ..db import queries as Q
from . import audit
from .audit import SYSTEM, Actor

METHODS = ("manual", "bank_transfer", "mobile_wallet", "card", "cash", "other")
STATUSES = ("trialing", "active", "past_due", "paused", "canceled")


def _public(row: dict) -> dict:
    out = dict(row)
    out["tenant_id"], out["plan_id"] = str(row["tenant_id"]), str(row["plan_id"])
    return out


async def get(ctx, tenant_id: str) -> dict:
    tid = uuid.UUID(str(tenant_id))
    async with ctx.db.platform() as tx:
        row = await tx.one(Q.SUBSCRIPTION_GET, tenant_id=tid)
        if not row:
            raise NotFound("Subscription not found.")
        payments = await tx.all(Q.PAYMENTS_LIST, tenant_id=tid, limit=50)
    return {"subscription": _public(row),
            "payments": [{**p, "id": str(p["id"]), "recorded_by": str(p["recorded_by"])} for p in payments]}


async def update(ctx, tenant_id: str, data: dict, actor: Actor) -> dict:
    tid = uuid.UUID(str(tenant_id))
    if data.get("status") and data["status"] not in STATUSES:
        raise ValidationFailed("Unknown status.", details={"field": "status"})
    async with ctx.db.platform() as tx:
        before = await tx.one(Q.SUBSCRIPTION_GET, tenant_id=tid)
        if not before:
            raise NotFound("Subscription not found.")
        plan_id = None
        if data.get("plan_code"):
            plan = await tx.one(Q.PLAN_BY_CODE, code=data["plan_code"])
            if not plan:
                raise ValidationFailed("Unknown plan.", details={"field": "plan_code"})
            plan_id = plan["id"]
            await tx.run(Q.TENANT_SET_PLAN, id=tid, plan_id=plan_id)
        await tx.run(Q.SUBSCRIPTION_UPDATE, tenant_id=tid, status=data.get("status"), grace_days=data.get("grace_days"),
                     trial_ends_at=data.get("trial_ends_at"),
                     cancel_at=data["cancel_at"] if "cancel_at" in data else before["cancel_at"], plan_id=plan_id)
        after = await tx.one(Q.SUBSCRIPTION_GET, tenant_id=tid)
        await audit.platform_event(tx, actor, "subscription.updated", tenant_id=str(tid), target_type="subscription",
                                   target_id=str(tid), before=_public(before), after=_public(after))
    return _public(after)


async def mark_paid(ctx, tenant_id: str, data: dict, actor: Actor) -> dict:
    tid = uuid.UUID(str(tenant_id))
    start, end = data["period_start"], data["period_end"]
    if end <= start:
        raise ValidationFailed("The period must end after it starts.", details={"field": "period_end"})
    if data.get("method", "manual") not in METHODS:
        raise ValidationFailed("Choose a payment method.", details={"field": "method"})
    if int(data["amount_minor"]) < 0:
        raise ValidationFailed("Amount cannot be negative.", details={"field": "amount_minor"})
    pay_id = uuid7()
    async with ctx.db.platform() as tx:
        if not await tx.one(Q.SUBSCRIPTION_GET, tenant_id=tid):
            raise NotFound("Subscription not found.")
        await tx.run(Q.PAYMENT_INSERT, id=pay_id, tenant_id=tid, amount_minor=int(data["amount_minor"]),
                     currency=(data.get("currency") or "BDT").upper()[:3], method=data.get("method", "manual"),
                     reference=(data.get("reference") or None), period_start=start, period_end=end,
                     recorded_by=uuid.UUID(actor.user_id), note=data.get("note"))
        await tx.run(Q.SUBSCRIPTION_ACTIVATE, tenant_id=tid, period_start=start, period_end=end)
        await audit.platform_event(tx, actor, "subscription.marked_paid", tenant_id=str(tid), target_type="payment",
                                   target_id=str(pay_id), after={k: str(v) for k, v in data.items()})
        row = await tx.one(Q.SUBSCRIPTION_GET, tenant_id=tid)
    return {"payment_id": str(pay_id), "subscription": _public(row)}


async def sweep(ctx, now: datetime | None = None) -> dict:
    """Nightly: active/trialing past their period -> past_due; past_due beyond grace -> paused. Data is never deleted."""
    now = now or datetime.now(UTC)
    async with ctx.db.platform() as tx:
        past_due = await tx.all(Q.SUBSCRIPTIONS_TO_PAST_DUE, now=now)
        paused = await tx.all(Q.SUBSCRIPTIONS_TO_PAUSED, now=now)
        for r in past_due:
            await audit.platform_event(tx, SYSTEM, "subscription.past_due", tenant_id=str(r["tenant_id"]))
        for r in paused:
            await audit.platform_event(tx, SYSTEM, "subscription.paused", tenant_id=str(r["tenant_id"]))
    return {"past_due": len(past_due), "paused": len(paused)}
