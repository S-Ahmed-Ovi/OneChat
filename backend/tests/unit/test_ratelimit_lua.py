"""The GCRA Lua script against a real Redis server, through redis-cli (no Python Redis client needed).

Set ONECHAT_TEST_REDIS_CLI="-h localhost -p 6379" to choose the server; skipped if redis-cli or the server is missing.
"""
from __future__ import annotations

import os
import shlex
import shutil
import subprocess
import uuid

import pytest

from onechat.core.ratelimit import GCRA_LUA, Limit

ARGS = shlex.split(os.environ.get("ONECHAT_TEST_REDIS_CLI", "-h localhost -p 6379"))


def cli(*args: str) -> list[str]:
    out = subprocess.run(["redis-cli", *ARGS, *args], capture_output=True, text=True, timeout=10)
    if out.returncode != 0:
        raise RuntimeError(out.stderr)
    return out.stdout.split()


@pytest.fixture(scope="module", autouse=True)
def _redis():
    if not shutil.which("redis-cli"):
        pytest.skip("redis-cli not installed")
    try:
        if cli("PING") != ["PONG"]:
            pytest.skip("redis not reachable")
    except Exception:
        pytest.skip("redis not reachable")


def hit(key: str, limit: Limit, now_ms: int) -> tuple[bool, int]:
    allowed, wait = cli("EVAL", GCRA_LUA, "1", key, str(now_ms), str(limit.interval_ms), str(limit.tolerance_ms), "1")
    return allowed == "1", int(wait)


def test_gcra_allows_burst_then_spaces_requests():
    key = "p:test:rl:" + uuid.uuid4().hex
    limit = Limit(limit=60, period_s=60, burst=3)   # 1/s, burst 3
    now = 1_000_000
    results = [hit(key, limit, now)[0] for _ in range(4)]
    assert results == [True, True, True, False]
    allowed, wait = hit(key, limit, now)
    assert not allowed and 0 < wait <= 1000
    assert hit(key, limit, now + 1000)[0] is True     # one token refilled after 1 s
    assert hit(key, limit, now + 1000)[0] is False


def test_gcra_keys_are_independent_and_expire():
    limit = Limit(limit=1, period_s=10, burst=1)
    a, b = "p:test:rl:" + uuid.uuid4().hex, "p:test:rl:" + uuid.uuid4().hex
    now = 5_000_000
    assert hit(a, limit, now)[0] and not hit(a, limit, now)[0]
    assert hit(b, limit, now)[0]
    ttl = int(cli("PTTL", a)[0])
    assert 0 < ttl <= 10_000 + 1000 + 10_000
