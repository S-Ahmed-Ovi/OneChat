"""GCRA rate limiting (generic cell rate algorithm) in one atomic Redis Lua call.

Allows `limit` requests per `period_s` with bursts up to `burst`. State is one key holding the
theoretical arrival time (TAT) in milliseconds, with a TTL, so idle limiters cost nothing.
"""
from __future__ import annotations

from dataclasses import dataclass

# KEYS[1] = key; ARGV = now_ms, emission_interval_ms, burst_tolerance_ms, cost
GCRA_LUA = """
local key = KEYS[1]
local now = tonumber(ARGV[1])
local interval = tonumber(ARGV[2])
local tolerance = tonumber(ARGV[3])
local cost = tonumber(ARGV[4])
local tat = tonumber(redis.call('GET', key) or now)
if tat < now then tat = now end
local new_tat = tat + interval * cost
local allow_at = new_tat - tolerance
if allow_at > now then
  return {0, allow_at - now}
end
redis.call('SET', key, new_tat, 'PX', math.ceil(new_tat - now) + 1000)
return {1, 0}
"""


@dataclass(frozen=True)
class Limit:
    limit: int          # requests per period
    period_s: float
    burst: int = 1      # extra requests allowed at once

    @property
    def interval_ms(self) -> int:
        return max(1, int(self.period_s * 1000 / self.limit))

    @property
    def tolerance_ms(self) -> int:
        return self.interval_ms * max(1, self.burst)


@dataclass(frozen=True)
class Decision:
    allowed: bool
    retry_after_s: float


class RateLimiter:
    """Async wrapper around the Lua script (redis.asyncio client)."""

    def __init__(self, redis):
        self._redis = redis
        self._script = redis.register_script(GCRA_LUA)

    async def hit(self, key: str, limit: Limit, now_ms: int, cost: int = 1) -> Decision:
        allowed, wait_ms = await self._script(keys=[key], args=[now_ms, limit.interval_ms, limit.tolerance_ms, cost])
        return Decision(bool(int(allowed)), int(wait_ms) / 1000.0)
