"""The Prometheus text output parses and keeps label values bounded and escaped."""
import asyncio
import re

from onechat.core.metrics import Registry

LINE = re.compile(r'^[a-zA-Z_:][a-zA-Z0-9_:]*(\{([a-zA-Z_][a-zA-Z0-9_]*="([^"\\]|\\.)*",?)*\})? -?[0-9.e+Inf]+$')


def test_counter_histogram_and_collectors_render_valid_text():
    r = Registry()
    c = r.counter("t_requests_total", "Requests", ("route", "status"))
    h = r.histogram("t_seconds", "Latency", ("route",), buckets=(0.1, 1))
    c.inc("/v1/tenants/{tenant_id}", "2xx")
    c.inc("/v1/tenants/{tenant_id}", "2xx")
    c.inc('/odd"route\\', "5xx")
    h.observe(0.05, "/a")
    h.observe(0.5, "/a")
    h.observe(3, "/a")

    async def gauges():
        return [("t_queue_depth", "Depth", {"queue": "ingest"}, 4)]

    async def broken():
        raise RuntimeError("redis down")

    text = asyncio.run(r.render([gauges, broken]))
    for line in text.strip().splitlines():
        assert line.startswith("#") or LINE.match(line), line
    assert 't_requests_total{route="/v1/tenants/{tenant_id}",status="2xx"} 2' in text
    assert 'route="/odd\\"route\\\\"' in text
    assert 't_seconds_bucket{route="/a",le="0.1"} 1' in text and 't_seconds_bucket{route="/a",le="1"} 2' in text
    assert 't_seconds_bucket{route="/a",le="+Inf"} 3' in text and 't_seconds_count{route="/a"} 3' in text
    assert 't_queue_depth{queue="ingest"} 4' in text
    assert 'onechat_collector_errors{collector="broken"} 1' in text      # a failing dependency does not break the scrape
    assert "onechat_process_uptime_seconds" in text


class FakeRedis:
    """Just enough of redis.asyncio for the shared-metrics hash."""

    def __init__(self):
        self.h: dict[str, float] = {}

    def pipeline(self, transaction=False):
        outer, ops = self, []

        class Pipe:
            def hincrbyfloat(self, key, field, delta):
                ops.append((field, delta))

            async def execute(self):
                for f, d in ops:
                    outer.h[f] = outer.h.get(f, 0.0) + d
        return Pipe()

    async def hgetall(self, key):
        return {f.encode(): str(v).encode() for f, v in self.h.items()}


def test_two_processes_sum_in_the_shared_hash():
    redis = FakeRedis()
    a, b = Registry(), Registry()
    for r in (a, b):
        r.counter("t_total", "T", ("status",))
        r.histogram("t_seconds", "S", (), buckets=(1,))
    a.metrics[0].inc("2xx")
    a.metrics[0].inc("2xx")
    b.metrics[0].inc("2xx")
    a.metrics[1].observe(0.5)
    b.metrics[1].observe(2)
    asyncio.run(a.flush(redis))
    asyncio.run(a.flush(redis))                 # a second flush sends no duplicate increments
    text = asyncio.run(b.render(redis=redis))   # b flushes its own deltas, then reads the totals
    assert 't_total{status="2xx"} 3' in text
    assert 't_seconds_bucket{le="1"} 1' in text and 't_seconds_bucket{le="+Inf"} 2' in text and "t_seconds_count 2" in text
    a.metrics[0].inc("2xx")
    text = asyncio.run(a.render(redis=redis))
    assert 't_total{status="2xx"} 4' in text
