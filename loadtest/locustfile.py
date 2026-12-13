"""HTTP load test for the answer path (Locust).

Run against a seeded workspace (`onechat demo seed --tenant acme-cloud`) with the playground limit raised:

    ONECHAT_PLAYGROUND_RPM=6000   # in infra/.env for the test, then restart api
    pip install locust
    ONECHAT_LT_TENANT=<workspace uuid> ONECHAT_LT_TOKEN=<console access token> \
    locust -f loadtest/locustfile.py --host https://<your-domain> --users 50 --spawn-rate 10 --run-time 5m --headless \
           --csv /tmp/onechat-lt

Each request is reported under the layer that answered it ("chat [l1]", "chat [faq_exact]", "chat [live]", …), so the
Locust tables show latency per cache layer; "first byte" entries time the first answer text. The question mix is the
demo gold set plus paraphrases and FAQs with a skewed popularity, like real support traffic. Use a mock or cheap
model: every cache miss is a real LLM call. Access tokens expire after 15 minutes; use a fresh one per run.
"""
from __future__ import annotations

import json
import os
import random
import time
from pathlib import Path

from locust import HttpUser, between, events, task

DEMO = Path(__file__).resolve().parents[1] / "backend" / "onechat" / "demo" / "acme_cloud"
TENANT = os.environ.get("ONECHAT_LT_TENANT", "")
TOKEN = os.environ.get("ONECHAT_LT_TOKEN", "")


def _mix() -> tuple[list[str], list[float]]:
    gold = json.loads((DEMO / "gold_set.json").read_text(encoding="utf-8"))
    pairs = json.loads((DEMO / "cache_pairs.json").read_text(encoding="utf-8"))
    faq = json.loads((DEMO / "tenant.json").read_text(encoding="utf-8")).get("faq", [])
    qs = [g["q"] for g in gold if not g.get("previous")] + [b for _, b in pairs["should_share"]]
    qs += [x for f in faq for x in (f.get("question_en"), f.get("question_bn")) if x]
    qs = list(dict.fromkeys(qs))
    random.Random(7).shuffle(qs)
    return qs, [1.0 / (r + 1) ** 1.1 for r in range(len(qs))]


QUESTIONS, WEIGHTS = _mix()


class Visitor(HttpUser):
    wait_time = between(0.5, 2.0)

    def on_start(self):
        if not TENANT or not TOKEN:
            raise RuntimeError("set ONECHAT_LT_TENANT and ONECHAT_LT_TOKEN")
        self.headers = {"Authorization": f"Bearer {TOKEN}", "Content-Type": "application/json"}

    @task
    def ask(self):
        q = random.choices(QUESTIONS, weights=WEIGHTS, k=1)[0]
        t0 = time.perf_counter()
        first = None
        layer, outcome, error = "live", None, None
        with self.client.post(f"/v1/tenants/{TENANT}/playground/chat", json={"question": q}, headers=self.headers,
                              stream=True, catch_response=True, name="chat (all)") as r:
            if r.status_code != 200:
                r.failure(f"HTTP {r.status_code}")
                return
            for line in r.iter_lines():
                if not line or not line.startswith(b"data: "):
                    continue
                ev = json.loads(line[6:])
                if ev["type"] == "delta" and first is None:
                    first = (time.perf_counter() - t0) * 1000
                elif ev["type"] == "error":
                    error = ev.get("code")
                elif ev["type"] == "done":
                    layer, outcome = ev.get("cache") or "live", ev.get("outcome")
            if error:
                r.failure(error)
            else:
                r.success()
        total = (time.perf_counter() - t0) * 1000
        events.request.fire(request_type="SSE", name=f"chat [{layer}]", response_time=total, response_length=0,
                            exception=None, context={"outcome": outcome})
        if first is not None:
            events.request.fire(request_type="SSE", name=f"first byte [{layer}]", response_time=first, response_length=0,
                                exception=None, context={})
