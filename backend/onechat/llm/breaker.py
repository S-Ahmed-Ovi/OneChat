"""Redis-backed circuit breaker shared by all API workers (same behaviour as InMemoryCircuitBreaker)."""
from __future__ import annotations

import time

from ..core import redis_keys


class RedisCircuitBreaker:
    def __init__(self, redis, threshold: int = 3, cool_down_s: int = 30):
        self._r = redis
        self.threshold = threshold
        self.cool_down_s = cool_down_s

    async def is_open(self, model_id: str) -> bool:
        until = await self._r.hget(redis_keys.circuit(model_id), "open_until")
        return bool(until) and float(until) > time.time()

    async def record_success(self, model_id: str) -> None:
        await self._r.delete(redis_keys.circuit(model_id))

    async def record_failure(self, model_id: str) -> None:
        key = redis_keys.circuit(model_id)
        fails = await self._r.hincrby(key, "fails", 1)
        await self._r.expire(key, self.cool_down_s * 4)
        if fails >= self.threshold:
            await self._r.hset(key, mapping={"open_until": time.time() + self.cool_down_s, "fails": 0})
