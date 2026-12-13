"""Semantic-cache threshold calibration and the cache benchmark.

Calibration (Phase 0, §6.2): the threshold is the lowest value at which NO "must not share" pair with equal
entity/number signatures would collide; pairs the signature already separates are blocked regardless of similarity.
The report says what share of "should share" pairs still hit at that threshold (target ≥ 99 %; usually lower, which
only means fewer hits, never wrong ones).

Benchmark: many simulated users asking a realistic mix (gold-set questions, paraphrases, FAQs, out-of-domain) with a
skewed popularity distribution, through the real cached answer path. Reports latency per path (FAQ hit, L1, L2,
live) and hit rates. Offline mode uses the in-memory search and cache store, the hashing embedder and a simulated LLM
with fixed latency; it measures OneChat's own overhead and the hit-rate effect, not provider latency.
"""
from __future__ import annotations

import asyncio
import json
import random
import time
from dataclasses import dataclass, field
from pathlib import Path

from ..cache import keys as K
from ..rag.query import Vocabulary, analyze
from .corpus import Corpus
from .harness import pctl


@dataclass
class Calibration:
    tau: float
    should_hit_rate: float
    should_pairs: int
    must_not_pairs: int
    blocked_by_signature: int
    max_collision_similarity: float | None
    misses: list[tuple[str, str, float]] = field(default_factory=list)


def _cos(a: list[float], b: list[float]) -> float:
    return sum(x * y for x, y in zip(a, b, strict=True))


async def calibrate_thresholds(embedder, pairs: dict, vocab: Vocabulary, *, floor: float = 0.85, ceiling: float = 0.995) -> Calibration:
    texts = sorted({t for p in pairs["should_share"] + pairs["must_not_share"] for t in p})
    analyses = {t: analyze(t, vocab=vocab) for t in texts}
    res = await embedder.embed([analyses[t].embed_text for t in texts], kind="query")
    vec = dict(zip(texts, res.vectors, strict=True))
    blocked, collide = 0, []
    for a, b in pairs["must_not_share"]:
        if K.signature(analyses[a]) != K.signature(analyses[b]):
            blocked += 1
        else:
            collide.append(_cos(vec[a], vec[b]))
    max_c = max(collide) if collide else None
    tau = min(ceiling, max(floor, round((max_c + 0.005) if max_c is not None else floor, 3)))
    sims = [(a, b, _cos(vec[a], vec[b])) for a, b in pairs["should_share"]]
    hit = [s for s in sims if s[2] >= tau and K.signature(analyses[s[0]]) == K.signature(analyses[s[1]])]
    return Calibration(tau, round(len(hit) / len(sims), 4) if sims else 0.0, len(sims), len(pairs["must_not_share"]), blocked,
                       round(max_c, 4) if max_c is not None else None,
                       sorted([(a, b, round(s, 3)) for a, b, s in sims if (a, b, s) not in hit], key=lambda x: x[2]))


def load_pairs(directory: str | Path) -> dict:
    return json.loads((Path(directory) / "cache_pairs.json").read_text(encoding="utf-8"))


# ------------------------------------------------------------------------------------------- benchmark
def question_mix(corpus: Corpus, pairs: dict, seed: int = 7) -> list[tuple[str, float]]:
    """(question, weight) with a Zipf-like popularity: a few questions are asked very often, most rarely."""
    rnd = random.Random(seed)
    qs: list[str] = [g.q for g in corpus.gold if not g.previous]
    qs += [b for a, b in pairs["should_share"]]                       # paraphrases of popular questions
    for f in corpus.tenant.get("faq", []):
        qs += [x for x in (f.get("question_en"), f.get("question_bn")) if x]
    qs = list(dict.fromkeys(qs))
    rnd.shuffle(qs)
    return [(q, 1.0 / (rank + 1) ** 1.1) for rank, q in enumerate(qs)]


class SimulatedLLM:
    """Fixed time to first token and token rate; answers cite [S1] and copy the first number from the excerpts so
    the exact-value check passes and grounded answers are cacheable."""

    def __init__(self, ttft_s: float = 0.8, tokens_per_s: float = 60.0, tokens: int = 40):
        self.ttft_s, self.tps, self.tokens = ttft_s, tokens_per_s, tokens
        self.calls = 0

    def __call__(self, req):
        from ..llm.types import Finished, TextDelta
        from ..rag import text as T
        self.calls += 1
        user = req.messages[-1].content
        nums = T.numbers(user.split("<<<EXCERPTS", 1)[-1])
        answer = (f"According to the excerpts, the value is {nums[0]} [S1]." if nums else "Here is what the excerpts say [S1].")

        async def gen():
            await asyncio.sleep(self.ttft_s)
            words = answer.split(" ")
            for i, w in enumerate(words):
                yield TextDelta(w + (" " if i < len(words) - 1 else ""))
            await asyncio.sleep(self.tokens / self.tps)
            yield Finished("stop")
        return gen()


@dataclass
class BenchResult:
    requests: int
    users: int
    wall_s: float
    by_path: dict[str, dict]
    hit_rate: float
    llm_calls: int
    errors: int
    singleflight: dict


async def run_bench(*, svc_factory, pipeline_factory, rag, cc, policy, mix: list[tuple[str, float]], users: int = 50,
                    requests_per_user: int = 20, seed: int = 11, llm=None, load_faqs=None) -> BenchResult:
    from ..cache.answer import Outcome
    rnd = random.Random(seed)
    qs, ws = zip(*mix, strict=True)
    timings: dict[str, list[float]] = {}
    errors = 0
    svc = svc_factory()

    async def user(uid: int) -> None:
        nonlocal errors
        for _ in range(requests_per_user):
            q = rnd.choices(qs, weights=ws, k=1)[0]
            out = Outcome()
            t0 = time.perf_counter()
            first = None
            try:
                async for ev in svc.answer(pipeline_factory(), rag, cc, policy, q, load_faqs=load_faqs, outcome=out):
                    if first is None and ev["type"] == "delta":
                        first = time.perf_counter() - t0
            except Exception:
                errors += 1
                continue
            total = (time.perf_counter() - t0) * 1000
            path = out.layer or ("live:" + (out.result.outcome or "unknown"))
            if out.follower and not out.layer:
                path = "singleflight_follower"
            timings.setdefault(path, []).append(total)

    t0 = time.perf_counter()
    await asyncio.gather(*[user(i) for i in range(users)])
    wall = time.perf_counter() - t0
    total = sum(len(v) for v in timings.values())
    hits = sum(len(v) for k, v in timings.items() if not k.startswith("live") and k != "singleflight_follower")
    by_path = {k: {"n": len(v), "share": round(len(v) / total, 4), "p50_ms": pctl(v, 50), "p95_ms": pctl(v, 95),
                   "p99_ms": pctl(v, 99)} for k, v in sorted(timings.items())}
    return BenchResult(total, users, round(wall, 2), by_path, round(hits / total, 4) if total else 0.0,
                       getattr(llm, "calls", -1), errors, dict(svc.sf.stats))
