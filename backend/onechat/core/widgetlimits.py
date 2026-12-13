"""Concurrency slots and the monthly message counter, each one atomic Redis Lua call.

Slots: a sorted set of request ids scored by start time. Entries older than the lease are dropped first, so a
crashed worker can never leak a slot for longer than the lease. Quota: INCR with a 40-day expiry; the caller
compares the returned count with the plan's monthly limit and gives the slot back with DECR when it refuses.
"""
from __future__ import annotations

from datetime import UTC, datetime

from . import redis_keys

# KEYS[1] = zset; ARGV = now_ms, lease_ms, limit, member
ACQUIRE_LUA = """
local key = KEYS[1]
local now = tonumber(ARGV[1])
local lease = tonumber(ARGV[2])
local limit = tonumber(ARGV[3])
redis.call('ZREMRANGEBYSCORE', key, '-inf', now - lease)
if redis.call('ZCARD', key) >= limit then
  return 0
end
redis.call('ZADD', key, now, ARGV[4])
redis.call('PEXPIRE', key, lease + 1000)
return 1
"""

# KEYS[1] = counter; ARGV = ttl_s
QUOTA_LUA = """
local n = redis.call('INCR', KEYS[1])
if n == 1 then redis.call('EXPIRE', KEYS[1], tonumber(ARGV[1])) end
return n
"""

SLOT_LEASE_MS = 120_000
QUOTA_TTL_S = 40 * 86400


def month_key(now: datetime | None = None) -> str:
    return (now or datetime.now(UTC)).strftime("%Y%m")


class WidgetLimits:
    def __init__(self, redis):
        self._redis = redis
        self._acquire = redis.register_script(ACQUIRE_LUA)
        self._quota = redis.register_script(QUOTA_LUA)

    async def acquire(self, tenant_id, request_id: str, limit: int, now_ms: int) -> bool:
        if limit <= 0:
            return True
        ok = await self._acquire(keys=[redis_keys.t(tenant_id, "conc")], args=[now_ms, SLOT_LEASE_MS, limit, request_id])
        return bool(int(ok))

    async def release(self, tenant_id, request_id: str) -> None:
        await self._redis.zrem(redis_keys.t(tenant_id, "conc"), request_id)

    async def count_message(self, tenant_id, now: datetime | None = None) -> int:
        return int(await self._quota(keys=[redis_keys.quota(tenant_id, month_key(now))], args=[QUOTA_TTL_S]))

    async def uncount_message(self, tenant_id, now: datetime | None = None) -> None:
        await self._redis.decr(redis_keys.quota(tenant_id, month_key(now)))

    async def used(self, tenant_id, now: datetime | None = None) -> int:
        raw = await self._redis.get(redis_keys.quota(tenant_id, month_key(now)))
        return int(raw or 0)
