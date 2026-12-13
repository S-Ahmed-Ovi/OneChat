"""Cache storage behind one interface.

* ``RedisCacheStore`` — production: Redis 8 strings/hashes with TTLs, the built-in query engine for vector search
  (one HNSW index per tenant and layer, TAG/NUMERIC filters applied inside the KNN query), ``SET NX`` locks and
  streams for cross-process singleflight.
* ``MemoryCacheStore`` — the same semantics in-process (dicts, brute-force cosine). Used by unit tests and the offline
  benchmark; the same contract tests run against Redis on the test stack.

Vectors are L2-normalised before storage, so cosine similarity = dot product. Similarity returned = 1 − distance.
"""
from __future__ import annotations

import asyncio
import math
import struct
import time
from dataclasses import dataclass, field
from typing import Protocol


@dataclass(frozen=True)
class VecHit:
    key: str
    similarity: float
    payload: bytes


class CacheStore(Protocol):
    async def get(self, key: str) -> bytes | None: ...
    async def set(self, key: str, value: bytes, ttl_s: int) -> None: ...
    async def hincr(self, key: str, fields: dict[str, int], ttl_s: int) -> None: ...
    async def hgetall(self, key: str) -> dict[str, int]: ...
    async def vec_put(self, index: str, prefix: str, key: str, vec: list[float], *, tags: dict[str, str],
                      nums: dict[str, int], payload: bytes, ttl_s: int) -> None: ...
    async def vec_knn(self, index: str, prefix: str, vec: list[float], *, k: int, tags: dict[str, str],
                      nums: dict[str, int]) -> list[VecHit]: ...
    async def lock(self, key: str, owner: str, ttl_s: int) -> bool: ...
    async def unlock(self, key: str, owner: str) -> None: ...
    async def xadd(self, key: str, data: bytes, ttl_s: int) -> None: ...
    async def xread(self, key: str, last_id: str, block_ms: int) -> list[tuple[str, bytes]]: ...
    async def purge_prefix(self, prefix: str) -> int: ...


def _norm(v: list[float]) -> list[float]:
    n = math.sqrt(sum(x * x for x in v))
    return [x / n for x in v] if n else list(v)


# ------------------------------------------------------------------------------------------- in-memory
@dataclass
class _Vec:
    vec: list[float]
    tags: dict[str, str]
    nums: dict[str, int]
    payload: bytes
    expires: float


@dataclass
class MemoryCacheStore:
    clock: callable = time.monotonic  # type: ignore[valid-type]
    kv: dict[str, tuple[bytes, float]] = field(default_factory=dict)
    hashes: dict[str, tuple[dict[str, int], float]] = field(default_factory=dict)
    vecs: dict[str, dict[str, _Vec]] = field(default_factory=dict)
    locks: dict[str, tuple[str, float]] = field(default_factory=dict)
    streams: dict[str, list[tuple[str, bytes]]] = field(default_factory=dict)
    _cond: asyncio.Condition | None = None
    _cond_loop: object = None
    _seq: int = 0

    def _alive(self, expires: float) -> bool:
        return expires > self.clock()

    async def get(self, key):
        hit = self.kv.get(key)
        return hit[0] if hit and self._alive(hit[1]) else None

    async def set(self, key, value, ttl_s):
        self.kv[key] = (bytes(value), self.clock() + ttl_s)

    async def hincr(self, key, fields, ttl_s):
        h, exp = self.hashes.get(key, ({}, 0.0))
        if not self._alive(exp):
            h = {}
        for f, n in fields.items():
            h[f] = h.get(f, 0) + int(n)
        self.hashes[key] = (h, self.clock() + ttl_s)

    async def hgetall(self, key):
        h = self.hashes.get(key)
        return dict(h[0]) if h and self._alive(h[1]) else {}

    async def vec_put(self, index, prefix, key, vec, *, tags, nums, payload, ttl_s):
        assert key.startswith(prefix)
        self.vecs.setdefault(index, {})[key] = _Vec(_norm(vec), dict(tags), dict(nums), bytes(payload), self.clock() + ttl_s)

    async def vec_knn(self, index, prefix, vec, *, k, tags, nums):
        q = _norm(vec)
        out = []
        for key, e in self.vecs.get(index, {}).items():
            if not self._alive(e.expires) or not key.startswith(prefix):
                continue
            if any(e.tags.get(t) != v for t, v in tags.items()) or any(e.nums.get(n) != v for n, v in nums.items()):
                continue
            out.append(VecHit(key, sum(a * b for a, b in zip(q, e.vec, strict=True)), e.payload))
        out.sort(key=lambda h: -h.similarity)
        return out[:k]

    async def lock(self, key, owner, ttl_s):
        cur = self.locks.get(key)
        if cur and self._alive(cur[1]):
            return False
        self.locks[key] = (owner, self.clock() + ttl_s)
        return True

    async def unlock(self, key, owner):
        cur = self.locks.get(key)
        if cur and cur[0] == owner:
            del self.locks[key]

    async def purge_prefix(self, prefix):
        n = 0
        for store in (self.kv, self.hashes, self.locks, self.streams):
            for k in [k for k in store if k.startswith(prefix)]:
                del store[k]
                n += 1
        for idx in [i for i in self.vecs if i.startswith(prefix)]:
            n += len(self.vecs.pop(idx))
        return n

    def _condition(self) -> asyncio.Condition:
        loop = asyncio.get_running_loop()
        if self._cond is None or self._cond_loop is not loop:
            self._cond, self._cond_loop = asyncio.Condition(), loop
        return self._cond

    async def xadd(self, key, data, ttl_s):
        self._seq += 1
        self.streams.setdefault(key, []).append((f"{self._seq}-0", bytes(data)))
        cond = self._condition()
        async with cond:
            cond.notify_all()

    async def xread(self, key, last_id, block_ms):
        def after():
            n = int(last_id.split("-")[0]) if last_id not in ("0", "0-0") else 0
            return [(i, d) for i, d in self.streams.get(key, []) if int(i.split("-")[0]) > n]
        got = after()
        if got or block_ms <= 0:
            return got
        cond = self._condition()
        try:
            async with cond:
                await asyncio.wait_for(cond.wait_for(lambda: bool(after())), timeout=block_ms / 1000)
        except TimeoutError:
            return []
        return after()


# ------------------------------------------------------------------------------------------- Redis 8
def _tag_escape(value: str) -> str:
    out = []
    for ch in value:
        if not (ch.isalnum() or ch == "_"):
            out.append("\\")
        out.append(ch)
    return "".join(out) or "none"


class RedisCacheStore:
    """``redis`` is a redis.asyncio client created with decode_responses=False (binary-safe)."""

    def __init__(self, redis):
        self.r = redis
        self._indexes: set[str] = set()

    async def get(self, key):
        return await self.r.get(key)

    async def set(self, key, value, ttl_s):
        await self.r.set(key, value, ex=max(1, int(ttl_s)))

    async def hincr(self, key, fields, ttl_s):
        pipe = self.r.pipeline(transaction=False)
        for f, n in fields.items():
            pipe.hincrby(key, f, int(n))
        pipe.expire(key, int(ttl_s))
        await pipe.execute()

    async def hgetall(self, key):
        raw = await self.r.hgetall(key)
        return {(k.decode() if isinstance(k, bytes) else k): int(v) for k, v in raw.items()}

    async def _ensure(self, index: str, prefix: str, dim: int, tags: list[str], nums: list[str]) -> None:
        if index in self._indexes:
            return
        schema: list = []
        for t in tags:
            schema += [t, "TAG"]
        for n in nums:
            schema += [n, "NUMERIC"]
        schema += ["vec", "VECTOR", "HNSW", "6", "TYPE", "FLOAT32", "DIM", str(dim), "DISTANCE_METRIC", "COSINE"]
        try:
            await self.r.execute_command("FT.CREATE", index, "ON", "HASH", "PREFIX", "1", prefix, "SCHEMA", *schema)
        except Exception as exc:  # already exists is fine; anything else is a real error
            if "already exists" not in str(exc).lower():
                raise
        self._indexes.add(index)

    async def vec_put(self, index, prefix, key, vec, *, tags, nums, payload, ttl_s):
        v = _norm(vec)
        await self._ensure(index, prefix, len(v), sorted(tags), sorted(nums))
        mapping: dict = {"vec": struct.pack(f"<{len(v)}f", *v), "payload": payload}
        mapping.update(tags)
        mapping.update({k: str(x) for k, x in nums.items()})
        pipe = self.r.pipeline(transaction=False)
        pipe.hset(key, mapping=mapping)
        pipe.expire(key, int(ttl_s))
        await pipe.execute()

    async def vec_knn(self, index, prefix, vec, *, k, tags, nums):
        if index not in self._indexes:
            try:
                await self.r.execute_command("FT.INFO", index)
                self._indexes.add(index)
            except Exception:
                return []                                   # nothing stored yet for this tenant/layer
        v = _norm(vec)
        filters = " ".join([f"@{t}:{{{_tag_escape(x)}}}" for t, x in sorted(tags.items())] +
                           [f"@{n}:[{x} {x}]" for n, x in sorted(nums.items())]) or "*"
        query = f"({filters})=>[KNN {int(k)} @vec $B AS dist]"
        res = await self.r.execute_command("FT.SEARCH", index, query, "PARAMS", "2", "B", struct.pack(f"<{len(v)}f", *v),
                                           "SORTBY", "dist", "RETURN", "2", "dist", "payload", "DIALECT", "2", "LIMIT", "0", str(k))
        hits = []
        for i in range(1, len(res), 2):
            key = res[i].decode() if isinstance(res[i], bytes) else res[i]
            fields = res[i + 1]
            d = {(fields[j].decode() if isinstance(fields[j], bytes) else fields[j]): fields[j + 1] for j in range(0, len(fields), 2)}
            dist = float(d["dist"])
            hits.append(VecHit(key, 1.0 - dist, d["payload"] if isinstance(d["payload"], bytes) else str(d["payload"]).encode()))
        return hits

    async def lock(self, key, owner, ttl_s):
        return bool(await self.r.set(key, owner, nx=True, ex=int(ttl_s)))

    async def unlock(self, key, owner):
        # compare-and-delete, so a lock that expired and was taken by someone else is not removed
        await self.r.eval("if redis.call('get', KEYS[1]) == ARGV[1] then return redis.call('del', KEYS[1]) end return 0",
                          1, key, owner)

    async def xadd(self, key, data, ttl_s):
        pipe = self.r.pipeline(transaction=False)
        pipe.xadd(key, {"d": data}, maxlen=500, approximate=True)
        pipe.expire(key, int(ttl_s))
        await pipe.execute()

    async def xread(self, key, last_id, block_ms):
        res = await self.r.xread({key: last_id}, count=100, block=block_ms or None)
        out = []
        for _stream, entries in res or []:
            for eid, fields in entries:
                eid = eid.decode() if isinstance(eid, bytes) else eid
                out.append((eid, fields.get(b"d") or fields.get("d")))
        return out

    async def purge_prefix(self, prefix):
        """Hard delete only (rare, admin-triggered): drop the tenant's vector indexes with their documents, then delete
        every remaining key under the prefix. Never used on the request path."""
        n = 0
        try:
            names = await self.r.execute_command("FT._LIST")
        except Exception:
            names = []
        for raw in names or []:
            name = raw.decode() if isinstance(raw, bytes) else raw
            if name.startswith(prefix):
                await self.r.execute_command("FT.DROPINDEX", name, "DD")
                self._indexes.discard(name)
        batch = []
        async for key in self.r.scan_iter(match=prefix + "*", count=500):   # braces are not glob characters
            batch.append(key)
            if len(batch) >= 500:
                n += await self.r.delete(*batch)
                batch = []
        if batch:
            n += await self.r.delete(*batch)
        return n
