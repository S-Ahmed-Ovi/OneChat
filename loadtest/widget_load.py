#!/usr/bin/env python3
"""Load test of the public widget path, standard library only (no Locust needed on the server).

Each simulated visitor does what the widget does: start a session, then ask 2–4 questions from the Acme Cloud
demo mix in one conversation, pausing like a person reads (think time). It reports, per outcome and for cached
vs live answers: time to first answer text, time to the complete answer, and errors.

    # on the server, for the test only: let one IP send more than a visitor would (default 20/min)
    ONECHAT_WIDGET_IP_RPM=10000 make up
    python3 loadtest/widget_load.py --base https://chat.example.com --key oc_pk_… --origin https://www.your-site.com \
        --visitors 20 --duration 300 --think 8 --json /tmp/widget-load.json
    # afterwards: remove ONECHAT_WIDGET_IP_RPM and restart the api

The origin must be on the key's allowed list. Every cache miss is a real model call and costs money: use a cheap
model or a mock provider for long runs. Numbers include network time from where you run this.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import random
import ssl
import statistics
import time
import uuid
from collections import defaultdict
from pathlib import Path
from urllib.parse import urlsplit

DEMO = Path(__file__).resolve().parents[1] / "backend" / "onechat" / "demo" / "acme_cloud"


def question_mix() -> tuple[list[str], list[float]]:
    try:
        gold = json.loads((DEMO / "gold_set.json").read_text(encoding="utf-8"))
        qs = list(dict.fromkeys(g["q"] for g in gold if not g.get("previous")))
    except FileNotFoundError:
        qs = ["How do refunds work?", "রিফান্ড পেতে কত দিন লাগে?", "Can I pay with bKash?", "backup koto din por por hoy?"]
    random.Random(7).shuffle(qs)
    return qs, [1.0 / (r + 1) ** 1.1 for r in range(len(qs))]       # skewed popularity, like real support traffic


class Http:
    """Minimal HTTP/1.1 client over asyncio streams: JSON POST/GET and server-sent events."""

    def __init__(self, base: str, insecure: bool):
        u = urlsplit(base)
        self.host, self.tls = u.hostname or "localhost", u.scheme == "https"
        self.port = u.port or (443 if self.tls else 80)
        self.ctx = ssl.create_default_context() if self.tls else None
        if self.ctx and insecure:
            self.ctx.check_hostname, self.ctx.verify_mode = False, ssl.CERT_NONE

    async def request(self, method: str, path: str, headers: dict, body: dict | None = None, on_event=None):
        reader, writer = await asyncio.open_connection(self.host, self.port, ssl=self.ctx)
        try:
            data = json.dumps(body).encode() if body is not None else b""
            head = [f"{method} {path} HTTP/1.1", f"Host: {self.host}", "Connection: close", "Accept-Encoding: identity",
                    *(f"{k}: {v}" for k, v in headers.items())]
            if body is not None:
                head += ["Content-Type: application/json", f"Content-Length: {len(data)}"]
            writer.write(("\r\n".join(head) + "\r\n\r\n").encode() + data)
            await writer.drain()
            status = int((await reader.readline()).split()[1])
            hdrs = {}
            while (line := await reader.readline()) not in (b"\r\n", b""):
                k, _, v = line.decode().partition(":")
                hdrs[k.strip().lower()] = v.strip()
            chunked = hdrs.get("transfer-encoding") == "chunked"

            async def chunks():
                if not chunked:
                    while piece := await reader.read(65536):
                        yield piece
                    return
                while True:
                    size = int((await reader.readline()).strip() or b"0", 16)
                    if size == 0:
                        return
                    yield await reader.readexactly(size)
                    await reader.readline()

            if on_event is None or status != 200:
                raw = b"".join([c async for c in chunks()])
                return status, json.loads(raw or b"{}") if raw[:1] in (b"{", b"[") else {}
            buf = ""
            async for c in chunks():
                buf += c.decode("utf-8", "replace")
                while "\n\n" in buf:
                    event, buf = buf.split("\n\n", 1)
                    for line in event.splitlines():
                        if line.startswith("data:"):
                            on_event(json.loads(line[5:]))
            return status, {}
        finally:
            writer.close()


class Stats:
    def __init__(self):
        self.first: dict[str, list[float]] = defaultdict(list)
        self.total: dict[str, list[float]] = defaultdict(list)
        self.outcomes: dict[str, int] = defaultdict(int)
        self.errors: dict[str, int] = defaultdict(int)
        self.sessions: list[float] = []

    @staticmethod
    def pct(xs: list[float], p: float) -> float | None:
        if not xs:
            return None
        xs = sorted(xs)
        return round(xs[min(len(xs) - 1, int(round(p / 100 * (len(xs) - 1))))] * 1000)

    def report(self, wall: float) -> dict:
        answers = sum(self.outcomes.values())
        out = {"answers": answers, "answers_per_minute": round(answers / wall * 60, 1), "outcomes": dict(self.outcomes),
               "errors": dict(self.errors),
               "session_ms": {"p50": self.pct(self.sessions, 50), "p95": self.pct(self.sessions, 95)}}
        for kind in sorted(set(self.total) | set(self.first)):
            out[f"{kind}_ms"] = {"n": len(self.total[kind]),
                                 "first_text_p50": self.pct(self.first[kind], 50), "first_text_p95": self.pct(self.first[kind], 95),
                                 "complete_p50": self.pct(self.total[kind], 50), "complete_p95": self.pct(self.total[kind], 95),
                                 "complete_p99": self.pct(self.total[kind], 99),
                                 "complete_mean": round(statistics.fmean(self.total[kind]) * 1000) if self.total[kind] else None}
        return out


async def visitor(http: Http, args, stats: Stats, stop_at: float, qs, weights, rnd: random.Random):
    origin = {"Origin": args.origin}
    while time.monotonic() < stop_at:
        t0 = time.perf_counter()
        status, s = await http.request("POST", "/v1/widget/session", origin, {"key": args.key, "visitor": uuid.uuid4().hex})
        if status != 200:
            stats.errors[f"session {status}"] += 1
            await asyncio.sleep(args.think)
            continue
        stats.sessions.append(time.perf_counter() - t0)
        headers = {**origin, "Authorization": f"Bearer {s['token']}"}
        conv = None
        for _ in range(rnd.randint(2, 4)):
            if time.monotonic() >= stop_at:
                return
            q = rnd.choices(qs, weights)[0]
            state = {"first": None, "done": None}
            t0 = time.perf_counter()

            def on_event(ev, state=state, t0=t0):
                nonlocal conv
                if ev.get("type") == "meta" and ev.get("conversation_id"):
                    conv = ev["conversation_id"]
                elif ev.get("type") == "delta" and state["first"] is None:
                    state["first"] = time.perf_counter() - t0
                elif ev.get("type") in ("done", "error"):
                    state["done"] = ev
            try:
                status, body = await asyncio.wait_for(
                    http.request("POST", "/v1/widget/chat", headers, {"question": q, "conversation_id": conv}, on_event), 120)
            except Exception as exc:                      # network trouble counts as an error, the run continues
                stats.errors[type(exc).__name__] += 1
                continue
            if status != 200:
                stats.errors[f"chat {status} {body.get('error', {}).get('code', '')}".strip()] += 1
            elif not state["done"] or state["done"].get("type") == "error":
                stats.errors["stream ended without done"] += 1
            else:
                kind = "cached" if state["done"].get("cached") else "live"
                stats.outcomes[state["done"].get("outcome", "?")] += 1
                stats.total[kind].append(time.perf_counter() - t0)
                if state["first"] is not None:
                    stats.first[kind].append(state["first"])
            await asyncio.sleep(rnd.uniform(0.5, 1.5) * args.think)


async def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--base", required=True)
    ap.add_argument("--key", required=True)
    ap.add_argument("--origin", required=True)
    ap.add_argument("--visitors", type=int, default=20)
    ap.add_argument("--duration", type=int, default=300, help="seconds")
    ap.add_argument("--think", type=float, default=8.0, help="seconds between a visitor's questions (randomised ±50%%)")
    ap.add_argument("--ramp", type=float, default=10.0, help="seconds over which visitors start")
    ap.add_argument("--insecure", action="store_true", help="skip TLS verification (self-signed test servers only)")
    ap.add_argument("--json", help="also write the report here")
    args = ap.parse_args()
    http, stats = Http(args.base, args.insecure), Stats()
    qs, weights = question_mix()
    start = time.monotonic()
    stop_at = start + args.duration

    async def delayed(i):
        await asyncio.sleep(args.ramp * i / max(1, args.visitors))
        await visitor(http, args, stats, stop_at, qs, weights, random.Random(i))
    await asyncio.gather(*(delayed(i) for i in range(args.visitors)))
    report = {"visitors": args.visitors, "duration_s": args.duration, "think_s": args.think, **stats.report(time.monotonic() - start)}
    print(json.dumps(report, indent=2, ensure_ascii=False))
    if args.json:
        Path(args.json).write_text(json.dumps(report, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    asyncio.run(main())
