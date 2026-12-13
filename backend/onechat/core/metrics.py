"""A small Prometheus text-format registry (no extra dependency).

Counters and histograms are recorded in memory by each process (two API workers, the Celery worker) and flushed as
deltas to one Redis hash every few seconds, so /metrics shows the sum over all processes whichever API worker
answers the scrape. Without Redis it falls back to this process's own numbers. Label values are bounded on purpose: routes are templates (/v1/tenants/{tenant_id}/…),
never raw paths, and there are no tenant or user ids in labels (cardinality and privacy).
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import math
import threading
import time
from collections import defaultdict
from collections.abc import Awaitable, Callable, Iterable

DEFAULT_BUCKETS = (0.025, 0.05, 0.1, 0.25, 0.5, 1, 2, 4, 8, 16, 30, 60)


def _esc(v: str) -> str:
    return str(v).replace("\\", "\\\\").replace("\n", "\\n").replace('"', '\\"')


def _labels(names: tuple[str, ...], values: tuple[str, ...], extra: str = "") -> str:
    parts = [f'{n}="{_esc(v)}"' for n, v in zip(names, values, strict=True)]
    if extra:
        parts.append(extra)
    return "{" + ",".join(parts) + "}" if parts else ""


def _num(v: float) -> str:
    if v == math.inf:
        return "+Inf"
    return repr(float(v)) if not float(v).is_integer() else str(int(v))


class Counter:
    def __init__(self, name: str, help_: str, labels: Iterable[str] = ()):
        self.name, self.help, self.labelnames = name, help_, tuple(labels)
        self._v: dict[tuple[str, ...], float] = defaultdict(float)
        self._lock = threading.Lock()

    def inc(self, *values: str, by: float = 1.0) -> None:
        with self._lock:
            self._v[tuple(str(v) for v in values)] += by

    def value(self, *values: str) -> float:
        return self._v.get(tuple(values), 0.0)

    def samples(self) -> list[tuple[str, tuple[str, ...], float]]:
        with self._lock:
            return [("", k, v) for k, v in self._v.items()]

    def render(self) -> list[str]:
        out = [f"# HELP {self.name} {self.help}", f"# TYPE {self.name} counter"]
        with self._lock:
            out += [f"{self.name}{_labels(self.labelnames, k)} {_num(v)}" for k, v in sorted(self._v.items())]
        return out


class Histogram:
    def __init__(self, name: str, help_: str, labels: Iterable[str] = (), buckets: tuple[float, ...] = DEFAULT_BUCKETS):
        self.name, self.help, self.labelnames = name, help_, tuple(labels)
        self.buckets = tuple(sorted(buckets)) + (math.inf,)
        self._counts: dict[tuple[str, ...], list[int]] = {}
        self._sum: dict[tuple[str, ...], float] = defaultdict(float)
        self._lock = threading.Lock()

    def observe(self, seconds: float, *values: str) -> None:
        key = tuple(str(v) for v in values)
        with self._lock:
            counts = self._counts.setdefault(key, [0] * len(self.buckets))
            for i, b in enumerate(self.buckets):
                if seconds <= b:
                    counts[i] += 1
            self._sum[key] += seconds

    def samples(self) -> list[tuple[str, tuple[str, ...], float]]:
        out = []
        with self._lock:
            for key, counts in self._counts.items():
                out += [(f"b:{_num(b)}", key, c) for b, c in zip(self.buckets, counts, strict=True)]
                out += [("sum", key, self._sum[key]), ("count", key, counts[-1])]
        return out

    def render(self) -> list[str]:
        out = [f"# HELP {self.name} {self.help}", f"# TYPE {self.name} histogram"]
        with self._lock:
            for key, counts in sorted(self._counts.items()):
                for b, c in zip(self.buckets, counts, strict=True):
                    le = 'le="' + _num(b) + '"'
                    out.append(f"{self.name}_bucket{_labels(self.labelnames, key, le)} {c}")
                out.append(f"{self.name}_sum{_labels(self.labelnames, key)} {_num(round(self._sum[key], 6))}")
                out.append(f"{self.name}_count{_labels(self.labelnames, key)} {counts[-1]}")
        return out


Collector = Callable[[], Awaitable[list[tuple[str, str, dict[str, str], float]]]]


class Registry:
    def __init__(self):
        self.started = time.time()
        self.metrics: list[Counter | Histogram] = []
        self.collectors: list[Collector] = []     # scrape-time gauges: (name, help, labels, value)

    def counter(self, *a, **kw) -> Counter:
        m = Counter(*a, **kw)
        self.metrics.append(m)
        return m

    def histogram(self, *a, **kw) -> Histogram:
        m = Histogram(*a, **kw)
        self.metrics.append(m)
        return m

    # ---------------------------------------------------------------- shared totals in Redis
    REDIS_KEY = "p:metrics"

    async def flush(self, redis) -> None:
        """Send this process's increments since the last flush to the shared hash."""
        flushed = self.__dict__.setdefault("_flushed", {})
        pipe = redis.pipeline(transaction=False)
        pending = []
        for m in self.metrics:
            for suffix, labels, value in m.samples():
                field = json.dumps([m.name, suffix, list(labels)], separators=(",", ":"))
                delta = value - flushed.get(field, 0.0)
                if delta:
                    pipe.hincrbyfloat(self.REDIS_KEY, field, delta)
                    pending.append((field, value))
        if pending:
            await pipe.execute()
            flushed.update(pending)

    async def _shared_lines(self, redis) -> list[str]:
        raw = await redis.hgetall(self.REDIS_KEY)
        series: dict[str, dict[tuple, dict[str, float]]] = defaultdict(lambda: defaultdict(dict))
        for f, v in raw.items():
            name, suffix, labels = json.loads(f.decode() if isinstance(f, bytes) else f)
            series[name][tuple(labels)][suffix] = float(v.decode() if isinstance(v, bytes) else v)
        lines: list[str] = []
        for m in self.metrics:
            kind = "histogram" if isinstance(m, Histogram) else "counter"
            lines += [f"# HELP {m.name} {m.help}", f"# TYPE {m.name} {kind}"]
            for labels, vals in sorted(series.get(m.name, {}).items()):
                if kind == "counter":
                    lines.append(f"{m.name}{_labels(m.labelnames, labels)} {_num(vals.get('', 0))}")
                    continue
                for b in m.buckets:
                    le = 'le="' + _num(b) + '"'
                    lines.append(f"{m.name}_bucket{_labels(m.labelnames, labels, le)} {_num(vals.get('b:' + _num(b), 0))}")
                lines.append(f"{m.name}_sum{_labels(m.labelnames, labels)} {_num(round(vals.get('sum', 0), 6))}")
                lines.append(f"{m.name}_count{_labels(m.labelnames, labels)} {_num(vals.get('count', 0))}")
        return lines

    async def render(self, collectors: Iterable[Collector] = (), redis=None) -> str:
        lines: list[str] = []
        shared = False
        if redis is not None:
            try:
                await self.flush(redis)
                lines = await self._shared_lines(redis)
                shared = True
            except Exception:
                lines = []
        if not shared:
            for m in self.metrics:
                lines += m.render()
        gauges: dict[str, tuple[str, list[str]]] = {}
        for collect in [*self.collectors, *collectors]:
            try:
                rows = await collect()
            except Exception:                      # a down dependency must not break the whole scrape
                rows = [("onechat_collector_errors", "Scrape-time collectors that failed", {"collector": collect.__name__}, 1)]
            for name, help_, labels, value in rows:
                lbl = "{" + ",".join(f'{k}="{_esc(v)}"' for k, v in sorted(labels.items())) + "}" if labels else ""
                gauges.setdefault(name, (help_, []))[1].append(f"{name}{lbl} {_num(value)}")
        gauges["onechat_process_uptime_seconds"] = ("Seconds since this process started",
                                                     [f"onechat_process_uptime_seconds {_num(round(time.time() - self.started, 1))}"])
        for name, (help_, rows) in sorted(gauges.items()):
            lines += [f"# HELP {name} {help_}", f"# TYPE {name} gauge", *rows]
        return "\n".join(lines) + "\n"


REGISTRY = Registry()
HTTP_REQUESTS = REGISTRY.counter("onechat_http_requests_total", "HTTP requests by route template and status class",
                                 ("method", "route", "status"))
HTTP_SECONDS = REGISTRY.histogram("onechat_http_request_duration_seconds",
                                  "Time to response headers (streams: until the first byte)", ("route",))
ANSWERS = REGISTRY.counter("onechat_answers_total", "Answers by channel, outcome and whether the cache answered",
                           ("channel", "outcome", "cached"))
ANSWER_SECONDS = REGISTRY.histogram("onechat_answer_duration_seconds", "Question to final answer event", ("channel", "cached"))
LLM_CALLS = REGISTRY.counter("onechat_llm_calls_total", "Model calls through the gateway by outcome", ("outcome",))
LLM_SECONDS = REGISTRY.histogram("onechat_llm_duration_seconds", "Model call duration (all attempts)", ())
LIMITS = REGISTRY.counter("onechat_widget_limited_total", "Widget requests refused by a limit", ("limit",))


async def flush_forever(redis, every_s: float = 5.0) -> None:
    """Background task for each process (API lifespan, Celery worker)."""
    while True:
        await asyncio.sleep(every_s)
        with contextlib.suppress(Exception):     # Redis briefly down: keep counting, flush next time
            await REGISTRY.flush(redis)
