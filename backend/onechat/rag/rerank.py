"""Rerankers behind one interface, with a hard timeout and automatic fallback to the lexical scorer.

Backends:
* ``LexicalReranker`` — no model: weighted term coverage of the question (plus its expansions) in each hit, with a
  bonus for terms in the section path. Always available; it is also the fallback.
* ``HostedReranker`` — an HTTP rerank API. Two wire formats: ``cohere`` (Cohere/Jina/Voyage style
  ``{model, query, documents, top_n}`` → ``results[{index, relevance_score}]``) and ``tei`` (the self-hosted
  text-embeddings-inference reranker, ``{query, texts}`` → ``[{index, score}]``).
* ``OnnxCrossEncoder`` — local ONNX (int8) cross-encoder via onnxruntime + tokenizers, run on ONE background thread.

``GuardedReranker`` enforces the budget (default 900 ms). On timeout or error it returns lexical scores at once.
For the local model a timed-out inference keeps running on its thread, so the guard does not queue behind it:
while that thread is busy, later requests go straight to the lexical scorer instead of waiting.
Which backend a plan uses is decided by gold-set results (``onechat eval --reranker ...``), not assumed.
"""
from __future__ import annotations

import asyncio
import concurrent.futures
import math
import threading
from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol

from . import lang
from . import text as T

if TYPE_CHECKING:
    from .query import QueryAnalysis
    from .retrieve import Hit


class Reranker(Protocol):
    name: str

    async def scores(self, a: QueryAnalysis, hits: list[Hit]) -> list[float]: ...


@dataclass(frozen=True)
class RerankOutcome:
    scores: list[float] | None
    used: str
    fallback_reason: str | None = None


def _passage(h: Hit, max_chars: int = 1500) -> str:
    return h.text[:max_chars]


class LexicalReranker:
    name = "lexical"

    async def scores(self, a, hits):
        return [self.score(a, h) for h in hits]

    @staticmethod
    def score(a, h) -> float:
        terms = [t for t in a.content_terms]
        extra = [t for t in a.expansion_terms if t not in terms]
        if not terms and not extra:
            return 0.0
        body = set(T.words(h.text))
        path = set(T.words(h.section_path + " " + h.doc_title))

        def has(t: str, words: set[str]) -> bool:
            if t in words:
                return True
            if len(t) >= 4:
                stem = t[: max(3, len(t) - 2)]
                return any(w.startswith(stem) for w in words)
            return False

        total = weight = 0.0
        for t, w in [(t, 1.0) for t in terms] + [(t, 0.5) for t in extra]:
            alts = {t} if T.is_bangla_word(t) or t in lang.NEUTRAL else {t, *T.words(lang.transliterate_word(t))}
            weight += w
            if any(has(x, body) for x in alts):
                total += w
            if any(has(x, path) for x in alts):
                total += 0.3 * w
        wanted = {v for _, v in a.entities} | set(a.codes)
        bonus = 0.3 if wanted and wanted & set(h.entities) else 0.0
        return min(1.0, total / (1.3 * weight) + bonus)


class HostedReranker:
    def __init__(self, http, *, url: str, model: str = "", api_key: str = "", wire: str = "cohere", max_chars: int = 1500):
        self.name = f"hosted:{wire}:{model}" if model else f"hosted:{wire}"
        self._http, self._url, self._model, self._key, self._wire, self._max = http, url, model, api_key, wire, max_chars

    async def scores(self, a, hits):
        docs = [_passage(h, self._max) for h in hits]
        headers = {"Authorization": f"Bearer {self._key}"} if self._key else {}
        if self._wire == "tei":
            r = await self._http.post(self._url, json={"query": a.normalized, "texts": docs, "truncate": True}, headers=headers)
            r.raise_for_status()
            items = r.json()
            key = "score"
        else:
            r = await self._http.post(self._url, headers=headers, json={
                "model": self._model, "query": a.normalized, "documents": docs, "top_n": len(docs)})
            r.raise_for_status()
            items = r.json().get("results", [])
            key = "relevance_score"
        out = [0.0] * len(hits)
        for it in items:
            out[int(it["index"])] = float(it[key])
        return out


class OnnxCrossEncoder:
    """Local cross-encoder (e.g. an int8 ONNX export of bge-reranker-v2-m3). One inference thread per process."""

    def __init__(self, model_dir: str, *, max_length: int = 512):
        import onnxruntime as ort
        from tokenizers import Tokenizer
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = 2
        self._session = ort.InferenceSession(f"{model_dir}/model.onnx", opts, providers=["CPUExecutionProvider"])
        self._tok = Tokenizer.from_file(f"{model_dir}/tokenizer.json")
        self._tok.enable_truncation(max_length)
        self._tok.enable_padding()
        self._inputs = {i.name for i in self._session.get_inputs()}
        self._pool = concurrent.futures.ThreadPoolExecutor(max_workers=1, thread_name_prefix="onechat-rerank")
        self._busy = threading.Event()
        self.name = f"onnx:{model_dir.rstrip('/').split('/')[-1]}"

    @property
    def busy(self) -> bool:
        return self._busy.is_set()

    def _infer(self, query: str, docs: list[str]) -> list[float]:
        self._busy.set()
        try:
            import numpy as np
            enc = self._tok.encode_batch([(query, d) for d in docs])
            feed = {"input_ids": np.array([e.ids for e in enc], dtype=np.int64),
                    "attention_mask": np.array([e.attention_mask for e in enc], dtype=np.int64)}
            if "token_type_ids" in self._inputs:
                feed["token_type_ids"] = np.array([e.type_ids for e in enc], dtype=np.int64)
            logits = self._session.run(None, feed)[0].reshape(len(docs), -1)[:, -1]
            return [1 / (1 + math.exp(-float(x))) for x in logits]
        finally:
            self._busy.clear()

    async def scores(self, a, hits):
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(self._pool, self._infer, a.normalized, [_passage(h) for h in hits])


class GuardedReranker:
    def __init__(self, primary: Reranker, *, timeout_s: float = 0.9, fallback: Reranker | None = None):
        self.primary = primary
        self.fallback = fallback or LexicalReranker()
        self.timeout_s = timeout_s

    async def rerank(self, a, hits) -> RerankOutcome:
        if not hits:
            return RerankOutcome([], self.primary.name)
        if self.primary is self.fallback or isinstance(self.primary, LexicalReranker):
            return RerankOutcome(await self.primary.scores(a, hits), self.primary.name)
        if getattr(self.primary, "busy", False):
            return RerankOutcome(await self.fallback.scores(a, hits), self.fallback.name, "busy")
        try:
            scores = await asyncio.wait_for(self.primary.scores(a, hits), timeout=self.timeout_s)
            return RerankOutcome(scores, self.primary.name)
        except TimeoutError:
            reason = "timeout"
        except Exception as exc:  # network, HTTP status, model error: fall back, never fail the answer
            reason = f"error:{type(exc).__name__}"
        return RerankOutcome(await self.fallback.scores(a, hits), self.fallback.name, reason)
