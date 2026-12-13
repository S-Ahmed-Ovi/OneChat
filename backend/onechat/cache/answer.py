"""The cached answer path (Phase 0, §6). One entry point for every channel.

Order, cheapest and most certain first:
  L0a FAQ exact → L1 exact answer → [singleflight] → embed once (L4) → L0b FAQ semantic + L2 semantic
  → pipeline (retrieval with L3) → write L1 + L2 when the result may be cached.

Rules:
* Never cached, never read: playground runs with an unsaved style or reranker override; questions containing personal data (email,
  phone, long digit runs); follow-ups that could not be safely turned into a standalone question.
* Written: grounded answers (completed stream, not cut by max_tokens, cited sources, numbers verified) with the
  plan TTL; clean fallbacks (gate refusal, model sentinel) for 10 minutes. Never: errors, truncated streams, smalltalk.
* Semantic hits must match tenant (separate index), reply language, kb/cfg/epoch, model and the entity/number
  signature (all filtered inside the store), then pass the threshold, the length-ratio guard and the intent check.
* Hits replay with the same events as a live answer: meta(source) → a few deltas → sources → done.
"""
from __future__ import annotations

import json
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime

from ..rag import text as T
from ..rag.embedding import EmbedResult
from ..rag.pipeline import Pipeline, RunResult, TenantRag
from ..rag.query import QueryAnalysis, analyze
from ..rag.retrieve import Context, Evidence, Hit, Retrieval
from . import keys as K
from .singleflight import SingleFlight
from .store import CacheStore

FALLBACK_TTL_S = 600
FAQ_TTL_S = 7 * 86400
L3_TTL_S = 600
L4_TTL_S = 86400
METRICS_TTL_S = 3 * 86400
REPLAY_PIECES = 6


def default_thresholds(model_name: str) -> tuple[float, float]:
    """(τ_faq, τ_l2) starting points per model family; calibrated values on the profile replace them."""
    m = model_name.lower()
    if "e5" in m:
        return 0.94, 0.97
    if "bge-m3" in m:
        return 0.90, 0.95
    return 0.92, 0.96


@dataclass
class CachePolicy:
    enabled: bool = True
    answer_ttl_s: int = 86400
    fallback_ttl_s: int = FALLBACK_TTL_S
    tau_faq: float = 0.92
    tau_l2: float = 0.96
    singleflight: bool = True


@dataclass
class CacheContext:
    tenant_id: str
    versions: K.Versions
    model_id: str                 # LLM chain head: answers from another model are a different cache entry
    embed_model: str
    generation: int = 1


# ------------------------------------------------------------------------------------------- L4: query embeddings
class CachingEmbedder:
    """Wraps an embedder; query embeddings are cached per tenant (24 h). Passages are never cached here."""

    def __init__(self, inner, store: CacheStore, tenant_id: str, counters: dict):
        self.inner, self.store, self.tid, self.counters = inner, store, tenant_id, counters
        self.model_name, self.dimension = inner.model_name, inner.dimension

    async def embed(self, texts: list[str], *, kind: str) -> EmbedResult:
        if kind != "query" or len(texts) != 1:
            return await self.inner.embed(texts, kind=kind)
        t0 = time.perf_counter()
        key = K.l4_key(self.tid, self.model_name, texts[0])
        raw = await self.store.get(key)
        if raw:
            self.counters["l4_hits"] = self.counters.get("l4_hits", 0) + 1
            return EmbedResult([json.loads(raw)], 0, int((time.perf_counter() - t0) * 1000))
        res = await self.inner.embed(texts, kind=kind)
        await self.store.set(key, json.dumps([round(x, 6) for x in res.vectors[0]]).encode(), L4_TTL_S)
        self.counters["l4_misses"] = self.counters.get("l4_misses", 0) + 1
        return res


# ------------------------------------------------------------------------------------------- L3: retrieval
def _dump_retrieval(r: Retrieval) -> bytes:
    return json.dumps({"hits": [asdict(h) for h in r.hits], "contexts": [asdict(c) for c in r.contexts],
                       "evidence": asdict(r.evidence), "reranker": r.reranker, "fallback": r.rerank_fallback},
                      ensure_ascii=False).encode()


def _load_retrieval(raw: bytes, ms: int) -> Retrieval:
    d = json.loads(raw)                                    # a fresh object every time: copy-on-read
    return Retrieval([Hit(**h) for h in d["hits"]], [Context(**c) for c in d["contexts"]], Evidence(**d["evidence"]),
                     {"embed": 0, "search": 0, "rerank": 0, "assemble": 0, "retrieval_total": ms, "l3_hit": 1},
                     reranker=d["reranker"], rerank_fallback=d["fallback"])


class CachingRetriever:
    def __init__(self, inner, store: CacheStore, cc: CacheContext, counters: dict):
        self.inner, self.store, self.cc, self.counters = inner, store, cc, counters

    async def retrieve(self, alias, a: QueryAnalysis, **kw) -> Retrieval:
        t0 = time.perf_counter()
        key = K.l3_key(self.cc.tenant_id, a, self.cc.versions, self.cc.generation)
        raw = await self.store.get(key)
        if raw:
            self.counters["l3_hits"] = self.counters.get("l3_hits", 0) + 1
            return _load_retrieval(raw, int((time.perf_counter() - t0) * 1000))
        r = await self.inner.retrieve(alias, a, **kw)
        await self.store.set(key, _dump_retrieval(r), L3_TTL_S)
        return r


# ------------------------------------------------------------------------------------------- FAQ (L0)
FaqLoader = Callable[[], Awaitable[list[dict]]]


async def build_faq_cache(store: CacheStore, cc: CacheContext, embedder, faqs: list[dict]) -> int:
    """Exact keys for every question variant and alias, and one semantic entry per (variant, answer language)."""
    v = cc.versions
    index, prefix = K.vec_index(cc.tenant_id, "faq", embedder.dimension, embedder.model_name)
    variants: list[tuple[str, dict]] = []
    for f in faqs:
        payload = {"faq_id": str(f["id"]), "answer": {"bn": f.get("answer_bn"), "en": f.get("answer_en")},
                   "question": {"bn": f.get("question_bn"), "en": f.get("question_en")}}
        for q in [f.get("question_bn"), f.get("question_en"), *(f.get("aliases") or [])]:
            if q and q.strip():
                variants.append((q, payload))
    for q, payload in variants:
        await store.set(K.faq_exact_key(cc.tenant_id, q, v), json.dumps(payload, ensure_ascii=False).encode(), FAQ_TTL_S)
    if variants:
        res = await embedder.embed([q for q, _ in variants], kind="query")
        for n, ((q, payload), vec) in enumerate(zip(variants, res.vectors, strict=True)):
            for lang in ("bn", "en"):
                if payload["answer"][lang]:
                    await store.vec_put(index, prefix, f"{prefix}{v.kb}:{v.epoch}:{n}:{lang}", vec,
                                        tags={"lang": lang}, nums={"kb": v.kb, "epoch": v.epoch},
                                        payload=json.dumps({**payload, "q": q}, ensure_ascii=False).encode(), ttl_s=FAQ_TTL_S)
    await store.set(K.faq_ready_key(cc.tenant_id, v), str(len(variants)).encode(), FAQ_TTL_S)
    return len(variants)


# ------------------------------------------------------------------------------------------- the service
@dataclass
class Outcome:
    """What the caller needs after the last event (usage accounting, persistence)."""
    layer: str | None = None          # faq_exact | l1 | faq_semantic | l2 | None (live pipeline)
    result: RunResult = field(default_factory=RunResult)
    cached_write: bool = False
    bypass: str | None = None
    follower: bool = False

    def observe(self, ev: dict) -> None:
        """Fill the result from the event stream when this request did not run the pipeline itself (singleflight
        follower), so callers can persist and account for it the same way."""
        r = self.result
        t = ev.get("type")
        if t == "meta" and self.layer is None and ev.get("layer"):
            self.layer = ev["layer"]
        if r.outcome:                     # filled directly by the pipeline or a cache hit
            return
        if t == "delta":
            self._text = getattr(self, "_text", "") + ev["text"]
        elif t == "sources":
            self._sources = ev["items"]
        elif t == "done":
            self.follower = True
            r.answer, r.sources = getattr(self, "_text", ""), getattr(self, "_sources", [])
            r.outcome, r.reply_lang = ev.get("outcome", ""), ev.get("reply_lang", "")


def _replay(text: str, sources: list[dict], *, layer: str, outcome: str, lang: str, debug: dict | None) -> list[dict]:
    events: list[dict] = [{"type": "meta", "source": "faq" if layer.startswith("faq") else "cache", "layer": layer}]
    if text:
        step = max(1, -(-len(text) // REPLAY_PIECES))
        events += [{"type": "delta", "text": text[i:i + step]} for i in range(0, len(text), step)]
    events.append({"type": "sources", "items": sources})
    done: dict = {"type": "done", "outcome": outcome, "reply_lang": lang, "cache": layer}
    if debug is not None:
        done["debug"] = debug
    events.append(done)
    return events


def cacheable(res: RunResult) -> int | None:
    """TTL class for a finished live run: 'answer', 'fallback' or None (never cache)."""
    if res.outcome == "answered":
        if res.finish_reason == "length" or res.verified is False or not any(s.get("cited") for s in res.sources):
            return None
        return 1
    if res.outcome in ("out_of_scope", "no_answer"):
        return 2
    return None


class AnswerService:
    def __init__(self, store: CacheStore, singleflight: SingleFlight | None = None):
        self.store = store
        self.sf = singleflight or SingleFlight(store)

    async def _metrics(self, tid: str, fields: dict[str, int]) -> None:
        day = datetime.now(UTC).strftime("%Y%m%d")
        await self.store.hincr(K.metrics_key(tid, day), {k: v for k, v in fields.items() if v}, METRICS_TTL_S)

    async def _faq_ready(self, cc: CacheContext, embedder, load_faqs: FaqLoader | None) -> None:
        if load_faqs is None or await self.store.get(K.faq_ready_key(cc.tenant_id, cc.versions)) is not None:
            return
        if not await self.store.lock(K.faq_ready_key(cc.tenant_id, cc.versions) + ":build", "b", 60):
            return                                             # another request is building it; this one just misses
        await build_faq_cache(self.store, cc, embedder, await load_faqs())

    async def answer(self, pipeline: Pipeline, rag: TenantRag, cc: CacheContext, policy: CachePolicy, question: str, *,
                     history: list[tuple[str, str]] | None = None, previous_question: str | None = None,
                     previous_reply: str | None = None, debug: bool = False, load_faqs: FaqLoader | None = None,
                     outcome: Outcome | None = None) -> AsyncIterator[dict]:
        out = outcome if outcome is not None else Outcome()
        t0 = time.perf_counter()
        counters: dict[str, int] = {"questions": 1}
        a = analyze(question, vocab=rag.vocab, previous_question=previous_question,
                    previous_reply=previous_reply if previous_reply in ("bn", "en") else None,  # type: ignore[arg-type]
                    default_reply=rag.default_reply if rag.default_reply in ("bn", "en") else "bn")  # type: ignore[arg-type]
        lang = a.language.reply
        lookup = a.followup.standalone if a.followup.is_followup else a.original
        bypass = None
        if not policy.enabled:
            bypass = "disabled"
        elif a.intent == "smalltalk":
            bypass = "smalltalk"
        elif a.followup.is_followup and a.followup.reason == "no_topic":
            bypass = "unresolved_followup"
        elif K.has_personal_data(question):
            bypass = "personal_data"
        out.bypass = bypass

        def ms() -> int:
            return int((time.perf_counter() - t0) * 1000)

        def cache_debug(layer: str | None, **extra) -> dict:
            return {"layer": layer, "bypass": bypass, "versions": cc.versions.tag(), "ms": ms(), **extra}

        def hit_debug(layer: str, **extra) -> dict | None:
            if not debug:
                return None
            return {**a.as_debug(), "cache": cache_debug(layer, **extra), "timing_ms": {"total": ms()}}

        async def run_live(vector=None) -> AsyncIterator[dict]:
            res = out.result
            async for ev in pipeline.run(rag, question, history=history, previous_question=previous_question,
                                         previous_reply=previous_reply, debug=debug, result=res, vector=vector, analysis=a):
                if ev["type"] == "done" and "debug" in ev:
                    ev["debug"]["cache"] = cache_debug(None, l3=counters.get("l3_hits", 0) > 0,
                                                       l4=counters.get("l4_hits", 0) > 0)
                if ev["type"] == "done":
                    ev["cache"] = None
                    ttl_class = cacheable(res) if bypass is None else None
                    if ttl_class is not None:
                        await self._write(cc, policy, a, lookup, lang, res, ttl_class, vector)
                        out.cached_write = True
                yield ev

        if bypass is not None:
            counters["bypass"] = 1
            async for ev in run_live():
                yield ev
            await self._metrics(cc.tenant_id, counters)
            return

        counters["lookups"] = 1
        embedder = pipeline.retriever.embedder
        # L0a FAQ exact (needs the FAQ cache for this kb/epoch; built lazily once per version)
        await self._faq_ready(cc, embedder, load_faqs)
        raw = await self.store.get(K.faq_exact_key(cc.tenant_id, lookup, cc.versions))
        if raw:
            faq = json.loads(raw)
            text = faq["answer"].get(lang)
            if text:
                yield_events = self._hit(out, counters, "faq_exact", text, [], "answered", lang,
                                         hit_debug("faq_exact", faq_id=faq["faq_id"]))
                for ev in yield_events:
                    yield ev
                await self._metrics(cc.tenant_id, counters)
                return
        # L1 exact
        l1 = K.l1_key(cc.tenant_id, lookup, lang, cc.versions, cc.model_id)
        raw = await self.store.get(l1)
        if raw:
            p = json.loads(raw)
            counters["saved_tokens"] = p.get("tokens_in", 0) + p.get("tokens_out", 0)
            counters["saved_cost_micros"] = p.get("cost_micros", 0)
            for ev in self._hit(out, counters, "l1", p["answer"], p["sources"], p["outcome"], lang,
                                hit_debug("l1")):
                yield ev
            await self._metrics(cc.tenant_id, counters)
            return

        async def produce() -> AsyncIterator[dict]:
            # one embedding (L4-cached) shared by L0b, L2 and retrieval
            cached_embedder = CachingEmbedder(embedder, self.store, cc.tenant_id, counters)
            vec = (await cached_embedder.embed([a.embed_text], kind="query")).vectors[0]
            hit = await self._semantic(cc, policy, a, lang, vec, embedder, rag.vocab)
            if hit is not None:
                layer, payload, sim = hit
                if layer == "l2":
                    counters["saved_tokens"] = payload.get("tokens_in", 0) + payload.get("tokens_out", 0)
                    counters["saved_cost_micros"] = payload.get("cost_micros", 0)
                for ev in self._hit(out, counters, layer, payload["text"], payload["sources"], payload["outcome"], lang,
                                    hit_debug(layer, similarity=round(sim, 4), matched=payload.get("q"))):
                    yield ev
                return
            counters["misses"] = 1
            pipeline.retriever = CachingRetriever(pipeline.retriever, self.store, cc, counters) \
                if not isinstance(pipeline.retriever, CachingRetriever) else pipeline.retriever
            async for ev in run_live(vec):
                yield ev

        source = self.sf.run(K.flight_key(l1), produce) if policy.singleflight and not debug else produce()
        async for ev in source:
            out.observe(ev)
            yield ev
        res = out.result
        if out.layer is None and res.usage:
            counters["tokens_in"] = int(res.usage.get("tokens_in") or 0)
            counters["tokens_out"] = int(res.usage.get("tokens_out") or 0)
            counters["cost_micros"] = int(round(float(res.usage.get("cost_usd_est") or 0) * 1_000_000))
        if out.layer is None and res.outcome in ("out_of_scope", "no_answer"):
            counters["fallbacks"] = 1
        await self._metrics(cc.tenant_id, counters)

    def _hit(self, out: Outcome, counters: dict, layer: str, text: str, sources: list[dict], outcome: str, lang: str,
             debug: dict | None) -> list[dict]:
        out.layer = layer
        out.result.answer, out.result.sources, out.result.outcome, out.result.reply_lang = text, sources, outcome, lang
        counters[f"hit_{layer}"] = 1
        return _replay(text, sources, layer=layer, outcome=outcome, lang=lang, debug=debug)

    async def _semantic(self, cc: CacheContext, policy: CachePolicy, a: QueryAnalysis, lang: str, vec, embedder, vocab):
        v = cc.versions
        # L0b FAQ semantic
        f_index, f_prefix = K.vec_index(cc.tenant_id, "faq", len(vec), cc.embed_model)
        hits = await self.store.vec_knn(f_index, f_prefix, vec, k=1, tags={"lang": lang}, nums={"kb": v.kb, "epoch": v.epoch})
        if hits and hits[0].similarity >= policy.tau_faq:
            p = json.loads(hits[0].payload)
            if K.signature(analyze(p["q"], vocab=vocab)) == K.signature(a) and p["answer"].get(lang):
                return "faq_semantic", {"text": p["answer"][lang], "sources": [], "outcome": "answered", "q": p["q"]}, \
                    hits[0].similarity
        # L2 semantic answers
        index, prefix = K.vec_index(cc.tenant_id, "l2", len(vec), cc.embed_model)
        hits = await self.store.vec_knn(index, prefix, vec, k=3, tags={"lang": lang, "model": cc.model_id, "sig": K.signature(a)},
                                        nums={"kb": v.kb, "cfg": v.cfg, "epoch": v.epoch})
        n = len(T.words(a.normalized))
        for h in hits:
            if h.similarity < policy.tau_l2:
                break
            p = json.loads(h.payload)
            if p.get("intent") == a.intent and K.length_ok(n, int(p.get("n", 0))):
                return "l2", {**p, "text": p["answer"]}, h.similarity
        return None

    async def _write(self, cc: CacheContext, policy: CachePolicy, a: QueryAnalysis, lookup: str, lang: str, res: RunResult,
                     ttl_class: int, vec) -> None:
        ttl = policy.answer_ttl_s if ttl_class == 1 else policy.fallback_ttl_s
        usage = res.usage or {}
        payload = {"answer": res.answer, "sources": res.sources, "outcome": res.outcome, "lang": lang, "intent": a.intent,
                   "q": lookup, "n": len(T.words(a.normalized)), "tokens_in": int(usage.get("tokens_in") or 0),
                   "tokens_out": int(usage.get("tokens_out") or 0),
                   "cost_micros": int(round(float(usage.get("cost_usd_est") or 0) * 1_000_000)),
                   "created": datetime.now(UTC).isoformat()}
        raw = json.dumps(payload, ensure_ascii=False).encode()
        await self.store.set(K.l1_key(cc.tenant_id, lookup, lang, cc.versions, cc.model_id), raw, ttl)
        if vec is not None:
            index, prefix = K.vec_index(cc.tenant_id, "l2", len(vec), cc.embed_model)
            v = cc.versions
            await self.store.vec_put(index, prefix, f"{prefix}{K._h(lookup, lang, v.tag(), cc.model_id)}", vec,
                                     tags={"lang": lang, "model": cc.model_id, "sig": K.signature(a)},
                                     nums={"kb": v.kb, "cfg": v.cfg, "epoch": v.epoch}, payload=raw, ttl_s=ttl)
