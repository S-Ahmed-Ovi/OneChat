"""Singleflight: identical concurrent questions share one pipeline run.

Two levels (Phase 0, §6.6):
* In-process: the first caller becomes the local leader; others in the same process follow its events from memory.
* Across processes: the local leader takes a Redis lock (SET NX, 30 s). If another process holds it, this process
  follows that leader's event stream instead of running the pipeline. Followers get every event in order, so they
  stream progressively too.
* Take-over: if no event arrives for ``wait_s`` seconds or the stream ends without a final event, the follower runs
  the pipeline itself. A failed leader never strands its followers.
The key is the L1 key, so only requests that would produce the same cache entry are merged.
"""
from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import AsyncIterator, Callable

from .store import CacheStore

FINAL = ("done",)


class _Flight:
    def __init__(self) -> None:
        self.events: list[dict] = []
        self.finished = False
        self.cond = asyncio.Condition()

    async def push(self, ev: dict) -> None:
        async with self.cond:
            self.events.append(ev)
            self.cond.notify_all()

    async def close(self) -> None:
        async with self.cond:
            self.finished = True
            self.cond.notify_all()

    async def follow(self) -> AsyncIterator[dict]:
        i = 0
        while True:
            async with self.cond:
                await self.cond.wait_for(lambda: len(self.events) > i or self.finished)  # noqa: B023 (evaluated inside this iteration)
                batch, done = self.events[i:], self.finished
            for ev in batch:
                yield ev
            i += len(batch)
            if done and i >= len(self.events):
                return


class SingleFlight:
    def __init__(self, store: CacheStore, *, wait_s: float = 20.0, lock_ttl_s: int = 30, stream_ttl_s: int = 60):
        self.store = store
        self.wait_s = wait_s
        self.lock_ttl_s = lock_ttl_s
        self.stream_ttl_s = stream_ttl_s
        self._local: dict[str, _Flight] = {}
        self.stats = {"leader": 0, "local_follower": 0, "remote_follower": 0, "takeover": 0}

    async def run(self, key: str, produce: Callable[[], AsyncIterator[dict]]) -> AsyncIterator[dict]:
        local = self._local.get(key)
        if local is not None:
            self.stats["local_follower"] += 1
            saw_final = False
            async for ev in local.follow():
                saw_final = saw_final or ev.get("type") in FINAL
                yield ev
            if not saw_final:                       # leader died mid-way: run it ourselves
                self.stats["takeover"] += 1
                async for ev in produce():
                    yield ev
            return
        flight = _Flight()
        self._local[key] = flight
        owner = uuid.uuid4().hex
        lock_key, cur_key = f"{key}:lock", f"{key}:cur"
        try:
            if await self.store.lock(lock_key, owner, self.lock_ttl_s):
                self.stats["leader"] += 1
                stream_key = f"{key}:ev:{owner}"            # one stream per leader: followers never see an older run
                await self.store.set(cur_key, owner.encode(), self.lock_ttl_s)
                try:
                    async for ev in produce():
                        await flight.push(ev)
                        await self.store.xadd(stream_key, json.dumps(ev, ensure_ascii=False, default=str).encode(),
                                              self.stream_ttl_s)
                        yield ev
                finally:
                    await self.store.unlock(lock_key, owner)
                return
            self.stats["remote_follower"] += 1
            saw_final = False
            leader = None
            for _ in range(20):                              # the leader publishes its id right after locking
                leader = await self.store.get(cur_key)
                if leader:
                    break
                await asyncio.sleep(0.025)
            stream = f"{key}:ev:{leader.decode()}" if leader else None
            async for ev in (self._follow_remote(stream) if stream else _empty()):
                saw_final = saw_final or ev.get("type") in FINAL
                await flight.push(ev)
                yield ev
            if not saw_final:
                self.stats["takeover"] += 1
                async for ev in produce():
                    await flight.push(ev)
                    yield ev
        finally:
            await flight.close()
            self._local.pop(key, None)

    async def _follow_remote(self, stream_key: str) -> AsyncIterator[dict]:
        last = "0"
        while True:
            entries = await self.store.xread(stream_key, last, int(self.wait_s * 1000))
            if not entries:
                return                                   # silence: leader gone; caller takes over
            for eid, data in entries:
                last = eid
                ev = json.loads(data)
                yield ev
                if ev.get("type") in FINAL:
                    return


async def _empty() -> AsyncIterator[dict]:
    return
    yield  # pragma: no cover
