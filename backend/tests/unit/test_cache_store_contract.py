"""One contract, two stores. The Redis run needs Redis 8 (query engine) at ONECHAT_TEST_REDIS (the test stack's
redis:8 container provides it); without it only the in-memory store is checked."""
from __future__ import annotations

import asyncio
import os
import uuid

import pytest

from onechat.cache.store import MemoryCacheStore, RedisCacheStore

REDIS_URL = os.environ.get("ONECHAT_TEST_REDIS", "redis://localhost:56379/15")


def _redis_store():
    try:
        import redis.asyncio as aioredis
    except ImportError:
        return None

    async def probe():
        r = aioredis.from_url(REDIS_URL, decode_responses=False)
        try:
            await r.execute_command("FT._LIST")
            return True
        except Exception:
            return False
        finally:
            await r.aclose()
    try:
        ok = asyncio.run(probe())
    except Exception:
        ok = False
    return (lambda: RedisCacheStore(aioredis.from_url(REDIS_URL, decode_responses=False))) if ok else None


STORES = [("memory", lambda: MemoryCacheStore())]
_r = _redis_store()
STORES.append(("redis", _r) if _r else pytest.param(("redis", None), marks=pytest.mark.skip(reason="no Redis 8 query engine")))


@pytest.fixture(params=STORES, ids=lambda p: p[0] if isinstance(p, tuple) else "redis")
def make(request):
    return request.param[1]


def run(c):
    return asyncio.run(c)


def test_kv_and_hash(make):
    async def go():
        s = make()
        p = f"t:{{{uuid.uuid4()}}}:"
        await s.set(p + "k", b"\x00\xffbin", 30)
        assert await s.get(p + "k") == b"\x00\xffbin" and await s.get(p + "missing") is None
        await s.hincr(p + "m", {"a": 2, "b": 1}, 30)
        await s.hincr(p + "m", {"a": 3}, 30)
        assert await s.hgetall(p + "m") == {"a": 5, "b": 1}
        assert await s.purge_prefix(p) >= 2 and await s.get(p + "k") is None
    run(go())


def test_vector_filters_order_and_isolation(make):
    async def go():
        s = make()
        ta, tb = f"t:{{{uuid.uuid4()}}}:", f"t:{{{uuid.uuid4()}}}:"
        for t in (ta, tb):
            idx, pre = t + "idx:l2:4:x", t + "l2:4:x:"
            await s.vec_put(idx, pre, pre + "1", [1, 0, 0, 0], tags={"lang": "en", "sig": "none", "model": "a-b"},
                            nums={"kb": 3, "cfg": 1}, payload=b"one", ttl_s=60)
            await s.vec_put(idx, pre, pre + "2", [0.9, 0.1, 0, 0], tags={"lang": "en", "sig": "none", "model": "a-b"},
                            nums={"kb": 3, "cfg": 1}, payload=b"two", ttl_s=60)
            await s.vec_put(idx, pre, pre + "3", [1, 0, 0, 0], tags={"lang": "bn", "sig": "none", "model": "a-b"},
                            nums={"kb": 3, "cfg": 1}, payload=b"bn", ttl_s=60)
            await s.vec_put(idx, pre, pre + "4", [1, 0, 0, 0], tags={"lang": "en", "sig": "f00", "model": "a-b"},
                            nums={"kb": 3, "cfg": 1}, payload=b"sig", ttl_s=60)
            await s.vec_put(idx, pre, pre + "5", [1, 0, 0, 0], tags={"lang": "en", "sig": "none", "model": "a-b"},
                            nums={"kb": 2, "cfg": 1}, payload=b"oldkb", ttl_s=60)
        if isinstance(s, RedisCacheStore):
            await asyncio.sleep(0.2)                         # indexing is asynchronous in Redis
        idx, pre = ta + "idx:l2:4:x", ta + "l2:4:x:"
        hits = await s.vec_knn(idx, pre, [1, 0, 0, 0], k=5, tags={"lang": "en", "sig": "none", "model": "a-b"},
                               nums={"kb": 3, "cfg": 1})
        assert [h.payload for h in hits] == [b"one", b"two"]
        assert abs(hits[0].similarity - 1.0) < 1e-5 and hits[1].similarity < hits[0].similarity
        assert all(h.key.startswith(pre) for h in hits)
        assert await s.vec_knn(ta + "idx:none:4:x", ta + "none:", [1, 0, 0, 0], k=1, tags={}, nums={}) == []
        await s.purge_prefix(ta)
        await s.purge_prefix(tb)
    run(go())


def test_locks_and_streams(make):
    async def go():
        s = make()
        p = f"t:{{{uuid.uuid4()}}}:"
        assert await s.lock(p + "l", "me", 5) and not await s.lock(p + "l", "you", 5)
        await s.unlock(p + "l", "you")                      # not the owner: no effect
        assert not await s.lock(p + "l", "you", 5)
        await s.unlock(p + "l", "me")
        assert await s.lock(p + "l", "you", 5)
        await s.xadd(p + "ev", b'{"type":"status"}', 30)
        await s.xadd(p + "ev", b'{"type":"done"}', 30)
        got = await s.xread(p + "ev", "0", 100)
        assert [d for _, d in got] == [b'{"type":"status"}', b'{"type":"done"}']
        assert await s.xread(p + "ev", got[-1][0], 50) == []
        await s.purge_prefix(p)
    run(go())
