"""Phase 6 platform-admin logic that needs no database: day merging, totals and bulk-action bookkeeping."""
from __future__ import annotations

import asyncio
import sys
import types
import uuid
from datetime import date

import pytest

from onechat.core.errors import Conflict, ValidationFailed
from onechat.services import platform_admin as pa


def test_days_are_merged_and_zero_filled():
    msgs = [{"day": date(2026, 12, 8), "answers": 10, "answered": 8, "errors": 1, "limited": 0, "cache_hits": 4,
             "active_tenants": 3, "p50_ms": 400, "p95_ms": 1900}]
    cost = [{"day": date(2026, 12, 8), "cost_micros": 5000, "llm_calls": 6, "llm_errors": 1},
            {"day": date(2026, 12, 3), "cost_micros": 700, "llm_calls": 1, "llm_errors": 0}]
    signups = [{"day": "2026-12-09", "signups": 2}]
    s = pa.merge_days(7, msgs, cost, signups, today=date(2026, 12, 9))
    assert [d["day"] for d in s] == [f"2026-12-0{i}" for i in range(3, 10)]
    assert s[0]["cost_micros"] == 700 and s[0]["answers"] == 0 and s[0]["p50_ms"] is None
    assert s[5]["answers"] == 10 and s[5]["cost_micros"] == 5000 and s[5]["p95_ms"] == 1900
    assert s[6]["signups"] == 2
    t = pa.summarize(s)
    assert t["answer_rate"] == 0.8 and t["cache_hit_rate"] == 0.4 and t["llm_error_rate"] == round(1 / 7, 4)
    assert t["cost_usd"] == 0.0057 and t["peak_active_tenants"] == 3 and t["signups"] == 2


def test_empty_window_has_no_rates():
    t = pa.summarize(pa.merge_days(7))
    assert t["answers"] == 0 and t["answer_rate"] is None and t["llm_error_rate"] is None


@pytest.fixture
def fake_tenants(monkeypatch):
    calls: list[tuple] = []
    mod = types.ModuleType("onechat.services.tenants")

    async def approve(ctx, tid, actor):
        if tid.endswith("0"):
            raise Conflict("Only pending workspaces can be approved.", code="not_pending")
        calls.append(("approve", tid))

    async def reject(ctx, tid, reason, actor):
        calls.append(("reject", tid, reason))

    async def suspend(ctx, tid, reason, actor):
        calls.append(("suspend", tid, reason))

    async def reactivate(ctx, tid, actor):
        calls.append(("reactivate", tid))

    mod.approve, mod.reject, mod.suspend, mod.reactivate = approve, reject, suspend, reactivate
    import onechat.services as pkg
    monkeypatch.setitem(sys.modules, "onechat.services.tenants", mod)
    monkeypatch.setattr(pkg, "tenants", mod, raising=False)
    return calls


def test_bulk_reports_each_id(fake_tenants):
    ok, bad = str(uuid.uuid4())[:-1] + "1", str(uuid.uuid4())[:-1] + "0"
    out = asyncio.run(pa.bulk(None, "approve", [ok, bad, ok], "", actor=None))
    assert out["succeeded"] == [ok]                      # duplicates removed
    assert out["failed"] == [{"id": bad, "code": "not_pending", "message": "Only pending workspaces can be approved."}]


@pytest.mark.parametrize("action", ["reject", "suspend"])
def test_bulk_refusals_need_a_reason(fake_tenants, action):
    with pytest.raises(ValidationFailed):
        asyncio.run(pa.bulk(None, action, [str(uuid.uuid4())], "  ", actor=None))
    out = asyncio.run(pa.bulk(None, action, [str(uuid.uuid4())], "Spam sign-up", actor=None))
    assert len(out["succeeded"]) == 1 and fake_tenants[-1][2] == "Spam sign-up"


def test_bulk_limits(fake_tenants):
    with pytest.raises(ValidationFailed):
        asyncio.run(pa.bulk(None, "approve", [], "", actor=None))
    with pytest.raises(ValidationFailed):
        asyncio.run(pa.bulk(None, "approve", [str(uuid.uuid4()) for _ in range(51)], "", actor=None))
    with pytest.raises(ValidationFailed):
        asyncio.run(pa.bulk(None, "delete", [str(uuid.uuid4())], "", actor=None))
