"""Ledger cost estimates. Prices are integer micro-USD per million tokens; costs are integer micro-USD."""
from __future__ import annotations

from .types import Prices, UsageReport


def _part(tokens: int, micros_per_mtok: int) -> int:
    # round half up, integer arithmetic only
    return (tokens * micros_per_mtok + 500_000) // 1_000_000


def cost_micros(usage: UsageReport, prices: Prices | None) -> int:
    if prices is None:
        return 0
    cached = max(0, min(usage.tokens_cached_in, usage.tokens_in))
    uncached = usage.tokens_in - cached
    cached_price = prices.cached_input_micros_per_mtok if prices.cached_input_micros_per_mtok is not None else prices.input_micros_per_mtok
    return _part(uncached, prices.input_micros_per_mtok) + _part(cached, cached_price) + _part(usage.tokens_out, prices.output_micros_per_mtok)


def usd(micros: int) -> str:
    return f"${micros / 1_000_000:,.4f}"
