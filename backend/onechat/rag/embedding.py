"""Embedding backends behind one interface.

* ``OpenAICompatEmbedder`` — hosted ``/embeddings`` (OpenAI, OpenRouter, Gemini's OpenAI endpoint, any compatible API).
* ``TEIEmbedder`` — the self-hosted embedding service (Hugging Face text-embeddings-inference) used for private
  processing. Called with ``truncate=false``: an input over the model limit is an error, never silently cut.
* ``HashingEmbedder`` — deterministic character n-gram hashing. No model, no network. Used by unit tests and the
  offline evaluation smoke run; it is **not** a quality embedder and is never offered as a tenant profile.

Every backend applies the profile's query/passage prefix (multilingual-e5 needs "query: " / "passage: "; bge-m3
needs none), L2-normalises when the profile says so, checks the dimension against the profile, and batches.
"""
from __future__ import annotations

import hashlib
import math
import time
from dataclasses import dataclass
from typing import Literal, Protocol

from . import text as T

Kind = Literal["query", "passage"]

KNOWN_PREFIXES = {
    "intfloat/multilingual-e5": ("query: ", "passage: "),
    "bge-m3": ("", ""),
    "text-embedding-3": ("", ""),
}


def suggested_prefixes(model_name: str) -> tuple[str, str]:
    for key, value in KNOWN_PREFIXES.items():
        if key in model_name:
            return value
    return ("", "")


class EmbeddingError(Exception):
    """Safe to show: never contains provider response bodies or keys."""


@dataclass(frozen=True)
class EmbedResult:
    vectors: list[list[float]]
    tokens: int | None
    latency_ms: int


class Embedder(Protocol):
    model_name: str
    dimension: int

    async def embed(self, texts: list[str], *, kind: Kind) -> EmbedResult: ...


def l2_normalize(v: list[float]) -> list[float]:
    n = math.sqrt(sum(x * x for x in v))
    return [x / n for x in v] if n > 0 else v


class _Base:
    batch_size = 32

    def __init__(self, *, model_name: str, dimension: int, query_prefix: str = "", passage_prefix: str = "",
                 normalize: bool = True):
        self.model_name = model_name
        self.dimension = dimension
        self.query_prefix = query_prefix
        self.passage_prefix = passage_prefix
        self.normalize = normalize

    def _prep(self, texts: list[str], kind: Kind) -> list[str]:
        prefix = self.query_prefix if kind == "query" else self.passage_prefix
        return [prefix + T.clean(t) for t in texts]

    def _finish(self, vectors: list[list[float]]) -> list[list[float]]:
        for v in vectors:
            if len(v) != self.dimension:
                raise EmbeddingError(f"The embedding model returned {len(v)} dimensions; the profile expects "
                                     f"{self.dimension}.")
        return [l2_normalize(v) for v in vectors] if self.normalize else vectors

    async def _batch(self, texts: list[str]) -> tuple[list[list[float]], int | None]:
        raise NotImplementedError

    async def embed(self, texts: list[str], *, kind: Kind) -> EmbedResult:
        t0 = time.perf_counter()
        prepared = self._prep(texts, kind)
        vectors: list[list[float]] = []
        tokens: int | None = 0
        for i in range(0, len(prepared), self.batch_size):
            vs, tk = await self._batch(prepared[i:i + self.batch_size])
            vectors.extend(vs)
            tokens = None if tokens is None or tk is None else tokens + tk
        return EmbedResult(self._finish(vectors), tokens, int((time.perf_counter() - t0) * 1000))


class OpenAICompatEmbedder(_Base):
    def __init__(self, http, *, base_url: str, api_key: str, timeout_s: float = 10.0, send_dimensions: bool | None = None,
                 extra_body: dict | None = None, **kw):
        super().__init__(**kw)
        self._http, self._url, self._key, self._timeout = http, base_url.rstrip("/") + "/embeddings", api_key, timeout_s
        # text-embedding-3 models accept a reduced "dimensions"; others reject the field.
        self._send_dims = send_dimensions if send_dimensions is not None else "text-embedding-3" in self.model_name
        self._extra = extra_body or {}

    async def _batch(self, texts):
        body = {"model": self.model_name, "input": texts, "encoding_format": "float", **self._extra}
        if self._send_dims:
            body["dimensions"] = self.dimension
        try:
            r = await self._http.post(self._url, json=body, timeout=self._timeout,
                                      headers={"Authorization": f"Bearer {self._key}"})
        except Exception as exc:
            raise EmbeddingError(f"The embedding service could not be reached ({type(exc).__name__}).") from None
        if r.status_code != 200:
            raise EmbeddingError(f"The embedding service returned HTTP {r.status_code}.")
        data = r.json()
        items = sorted(data.get("data", []), key=lambda d: d.get("index", 0))
        if len(items) != len(texts):
            raise EmbeddingError("The embedding service returned the wrong number of vectors.")
        return [d["embedding"] for d in items], (data.get("usage") or {}).get("prompt_tokens")


class TEIEmbedder(_Base):
    def __init__(self, http, *, base_url: str, timeout_s: float = 10.0, truncate: bool = False, **kw):
        """``truncate=True`` exists only for the evaluation baseline, which reproduces the previous pipeline's silent
        truncation. OneChat's own ingestion and queries never set it."""
        super().__init__(**kw)
        self._http, self._url, self._timeout, self._truncate = http, base_url.rstrip("/") + "/embed", timeout_s, truncate

    async def _batch(self, texts):
        try:
            r = await self._http.post(self._url, json={"inputs": texts, "normalize": self.normalize, "truncate": self._truncate},
                                      timeout=self._timeout)
        except Exception as exc:
            raise EmbeddingError(f"The local embedding service could not be reached ({type(exc).__name__}).") from None
        if r.status_code == 413 or (r.status_code == 422 and "long" in r.text.lower()):
            raise EmbeddingError("A chunk is longer than the embedding model accepts. Lower the chunk size.")
        if r.status_code != 200:
            raise EmbeddingError(f"The local embedding service returned HTTP {r.status_code}.")
        return r.json(), None


class HashingEmbedder(_Base):
    """Character 3–5-gram + word feature hashing into ``dimension`` buckets with signed hashing. Test-only."""

    def __init__(self, dimension: int = 256, **kw):
        kw.setdefault("model_name", f"hashing-{dimension}")
        super().__init__(dimension=dimension, **kw)

    def _vec(self, text: str) -> list[float]:
        v = [0.0] * self.dimension
        sf = T.search_form(text)
        feats = list(T.words(sf))
        padded = f" {sf} "
        for n in (3, 4, 5):
            feats.extend(padded[i:i + n] for i in range(len(padded) - n + 1))
        for f in feats:
            h = int.from_bytes(hashlib.blake2b(f.encode(), digest_size=8).digest(), "little")
            v[h % self.dimension] += 1.0 if (h >> 63) & 1 else -1.0
        return v

    async def _batch(self, texts):
        return [self._vec(t) for t in texts], sum(len(t.split()) for t in texts)
