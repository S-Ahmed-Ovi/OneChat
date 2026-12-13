"""Hybrid retrieval: one batched embed, one ``_msearch`` (3 bodies), RRF, metadata boost, rerank, MMR, small-to-big.

Raw evidence (kNN cosine, BM25 scores, lexical coverage, entity agreement) is kept on every hit for the gate and
the playground. RRF only orders results; the gate never sees RRF scores.
There are no locks around search calls: each request does its own embed + ``_msearch`` + ``mget``.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field

from . import lang
from . import text as T
from .query import CONTEXT_PARENTS, QueryAnalysis
from .rerank import GuardedReranker, LexicalReranker

FIELDS = ["section_path^2.5", "doc_title^2", "text", "text.en^0.7", "text.exact^0.5"]
SOURCE_EXCLUDES = ["embedding"]


@dataclass(frozen=True)
class RetrievalConfig:
    knn_k: int = 40
    bm25_size: int = 40
    rrf_k: int = 60
    rerank_candidates: int = 20
    mmr_lambda: float = 0.7
    final_children: int = 8
    use_expanded: bool = True
    lexical_msm: str = "2<70%"
    expanded_msm: str = "2<50%"
    entity_boost: float = 2.0
    metadata_boost: bool = True


@dataclass
class Hit:
    chunk_id: str
    doc_id: str
    parent_id: str | None
    doc_title: str
    section_path: str
    page: int | None
    text: str
    context_header: str
    source_type: str
    seq: int
    entities: list[str] = field(default_factory=list)
    numbers: list[str] = field(default_factory=list)
    url: str | None = None
    cos: float | None = None
    bm25_raw: float | None = None
    bm25_exp: float | None = None
    rrf: float = 0.0
    rerank: float | None = None
    ranks: dict[str, int] = field(default_factory=dict)

    def debug(self) -> dict:
        return {"chunk_id": self.chunk_id, "doc": self.doc_title, "section": self.section_path, "page": self.page,
                "cos": _r(self.cos), "bm25_raw": _r(self.bm25_raw), "bm25_exp": _r(self.bm25_exp), "rrf": _r(self.rrf, 5),
                "rerank": _r(self.rerank), "ranks": self.ranks, "preview": self.text[len(self.context_header):][:220].strip()}


@dataclass
class Context:
    sid: str                    # S1, S2, … as cited by the model
    doc_id: str
    doc_title: str
    section: str
    page: int | None
    text: str
    chunk_ids: list[str]
    url: str | None = None

    def source(self) -> dict:
        return {"id": self.sid, "doc_id": self.doc_id, "title": self.doc_title, "section": self.section,
                "page": self.page, "url": self.url}


@dataclass
class Evidence:
    cos1: float                 # best raw cosine among child hits (0 when kNN returned nothing)
    lex: float                  # share of the question's content terms found in the top-3 hits
    any_bm25: bool
    scope: bool                 # a tenant glossary term marked in_scope matched the question
    ent: bool                   # an entity in the question also appears on a hit

    def debug(self) -> dict:
        return {"cos1": _r(self.cos1), "lex": _r(self.lex), "any_bm25": self.any_bm25, "scope": self.scope, "ent": self.ent}


@dataclass
class Retrieval:
    hits: list[Hit]
    contexts: list[Context]
    evidence: Evidence
    timings: dict[str, int]
    reranker: str
    rerank_fallback: str | None = None


def _r(v: float | None, n: int = 4) -> float | None:
    return None if v is None else round(float(v), n)


def cosine_from_knn_score(score: float) -> float:
    """Invert OpenSearch's Lucene inner-product score transform (ip>0: ip+1, else 1/(1-ip)).
    With normalised vectors inner product equals cosine."""
    return score - 1.0 if score > 1.0 else 1.0 - 1.0 / score if score > 0 else -1.0


# ------------------------------------------------------------------------------------------- query bodies
def _lexical_body(query: str, msm: str, size: int, should: list[dict], filters: list[dict]) -> dict:
    return {
        "size": size, "_source": {"excludes": SOURCE_EXCLUDES},
        "query": {"bool": {
            "filter": [{"term": {"kind": "child"}}, *filters],
            "must": [{"multi_match": {"query": query, "type": "best_fields", "fields": FIELDS, "minimum_should_match": msm}}],
            **({"should": should} if should else {}),
        }},
    }


def build_msearch(alias: str, a: QueryAnalysis, vector: list[float] | None, cfg: RetrievalConfig,
                  entity_modes: dict[str, tuple[str, float]] | None = None) -> tuple[list[dict], list[str]]:
    """Returns the ``_msearch`` body and the name of each list in order."""
    entity_modes = entity_modes or {}
    should: list[dict] = []
    filters: list[dict] = []
    for name, value in a.entities:
        mode, boost = entity_modes.get(name, ("boost", cfg.entity_boost))
        if mode == "filter":
            filters.append({"term": {"entities": value}})
        else:
            should.append({"term": {"entities": {"value": value, "boost": boost}}})
    for c in a.codes:
        should.append({"term": {"entities": {"value": c, "boost": cfg.entity_boost}}})
    body: list[dict] = []
    names: list[str] = []
    if vector is not None:
        knn_filter = {"bool": {"filter": [{"term": {"kind": "child"}}, *filters]}} if filters else {"term": {"kind": "child"}}
        body += [{"index": alias}, {"size": cfg.knn_k, "_source": {"excludes": SOURCE_EXCLUDES},
                                    "query": {"knn": {"embedding": {"vector": vector, "k": cfg.knn_k, "filter": knn_filter}}}}]
        names.append("knn")
    body += [{"index": alias}, _lexical_body(a.lexical, cfg.lexical_msm, cfg.bm25_size, should, filters)]
    names.append("bm25_raw")
    if cfg.use_expanded and a.expanded != a.lexical:
        body += [{"index": alias}, _lexical_body(a.expanded, cfg.expanded_msm, cfg.bm25_size, should, filters)]
        names.append("bm25_exp")
    return body, names


def _hit(src: dict, hid: str) -> Hit:
    return Hit(chunk_id=src.get("chunk_id") or hid, doc_id=src.get("doc_id", ""), parent_id=src.get("parent_id"),
               doc_title=src.get("doc_title", ""), section_path=src.get("section_path", ""), page=src.get("page"),
               text=src.get("text", ""), context_header=src.get("context_header", ""), source_type=src.get("source_type", ""),
               seq=int(src.get("seq") or 0), entities=list(src.get("entities") or []), numbers=list(src.get("numbers") or []),
               url=src.get("url"))


def fuse(responses: list[dict], names: list[str], rrf_k: int) -> list[Hit]:
    by_id: dict[str, Hit] = {}
    for name, resp in zip(names, responses, strict=True):
        if "error" in resp:
            raise RuntimeError(f"search list {name} failed: {resp['error'].get('type', 'error')}")
        for rank, h in enumerate(resp["hits"]["hits"], 1):
            hit = by_id.get(h["_id"]) or _hit(h["_source"], h["_id"])
            by_id[h["_id"]] = hit
            hit.ranks[name] = rank
            hit.rrf += 1.0 / (rrf_k + rank)
            if name == "knn":
                hit.cos = cosine_from_knn_score(h["_score"])
            elif name == "bm25_raw":
                hit.bm25_raw = h["_score"]
            else:
                hit.bm25_exp = h["_score"]
    return sorted(by_id.values(), key=lambda x: (-x.rrf, x.chunk_id))


def metadata_boost(hits: list[Hit], a: QueryAnalysis, rrf_k: int) -> None:
    """Hits whose document is named in the question, or that carry a code/entity from it, are ranked as if they
    had come first in one extra list. Cheap, explicit, and visible in ``ranks['meta']``."""
    q_words = set(T.words(a.normalized))
    wanted = {v for _, v in a.entities} | set(a.codes)
    matched = []
    for h in hits:
        title_words = [w for w in T.words(h.doc_title) if len(w) > 2]
        named = bool(title_words) and sum(w in q_words for w in title_words) / len(title_words) >= 0.6
        if named or (wanted and wanted & set(h.entities)):
            matched.append(h)
    for rank, h in enumerate(matched, 1):
        h.ranks["meta"] = rank
        h.rrf += 1.0 / (rrf_k + rank)
    hits.sort(key=lambda x: (-x.rrf, x.chunk_id))


def _stem_match(term: str, words: set[str]) -> bool:
    if term in words:
        return True
    if len(term) < 4:
        return False
    stem = term[: max(3, len(term) - 2)]
    return any(w.startswith(stem) for w in words)


def lexical_coverage(a: QueryAnalysis, hits: list[Hit]) -> float:
    """Share of the question's content terms (or their Bangla transliteration/glossary expansion) found in the
    top-3 hits. Question words are already removed from ``content_terms``."""
    terms = [t for t in a.content_terms if not t.isdigit()]
    if not terms:
        return 0.0
    words: set[str] = set()
    for h in hits[:3]:
        words.update(T.words(h.text))
    found = 0
    for t in terms:
        alts = {t}
        if not T.is_bangla_word(t):
            alts.update(T.words(lang.transliterate_word(t)))
        if any(_stem_match(x, words) for x in alts) or any(_stem_match(x, words) for x in a.expansion_terms if x.startswith(t[:3])):
            found += 1
    return found / len(terms)


def _jaccard(a: str, b: str) -> float:
    sa, sb = set(T.words(a)), set(T.words(b))
    return len(sa & sb) / len(sa | sb) if sa and sb else 0.0


def mmr(hits: list[Hit], n: int, lam: float) -> list[Hit]:
    """Maximal marginal relevance over relevance (rerank score, else normalised RRF) with a similarity that mixes
    "same document" and word overlap, so one long document cannot take every slot."""
    if len(hits) <= 1:
        return hits[:n]
    rel = [h.rerank if h.rerank is not None else h.rrf for h in hits]
    lo, hi = min(rel), max(rel)
    rel = [(r - lo) / (hi - lo) if hi > lo else 1.0 for r in rel]
    chosen: list[int] = [0]
    while len(chosen) < min(n, len(hits)):
        best, best_score = None, -1e9
        for i in range(len(hits)):
            if i in chosen:
                continue
            sim = max(0.5 * (hits[i].doc_id == hits[j].doc_id) + 0.5 * _jaccard(hits[i].text, hits[j].text) for j in chosen)
            score = lam * rel[i] - (1 - lam) * sim
            if score > best_score:
                best, best_score = i, score
        assert best is not None
        chosen.append(best)
    return [hits[i] for i in chosen]


async def assemble(search, alias: str, hits: list[Hit], max_parents: int) -> tuple[list[Context], int]:
    """Small-to-big: fetch the parent sections of the top hits in one ``mget``; fall back to the child text."""
    order: list[str] = []
    for h in hits:
        key = h.parent_id or h.chunk_id
        if key not in order:
            order.append(key)
        if len(order) >= max_parents:
            break
    parents: dict[str, dict] = {}
    t0 = time.perf_counter()
    ids = [h.parent_id for h in hits if h.parent_id and h.parent_id in order]
    if ids:
        resp = await search.mget(body={"ids": list(dict.fromkeys(ids))}, index=alias)
        parents = {d["_id"]: d["_source"] for d in resp["docs"] if d.get("found")}
    ms = int((time.perf_counter() - t0) * 1000)
    contexts: list[Context] = []
    for n, key in enumerate(order, 1):
        members = [h for h in hits if (h.parent_id or h.chunk_id) == key]
        h0 = members[0]
        src = parents.get(key)
        contexts.append(Context(
            sid=f"S{n}", doc_id=h0.doc_id, doc_title=h0.doc_title, section=h0.section_path,
            page=(src or {}).get("page", h0.page), text=(src or {}).get("text", h0.text),
            chunk_ids=[m.chunk_id for m in members], url=h0.url))
    return contexts, ms


class Retriever:
    def __init__(self, search, embedder, cfg: RetrievalConfig | None = None, reranker: GuardedReranker | None = None):
        self.search, self.embedder = search, embedder
        self.cfg = cfg or RetrievalConfig()
        self.reranker = reranker or GuardedReranker(LexicalReranker())

    async def retrieve(self, alias: str, a: QueryAnalysis, *, entity_modes: dict[str, tuple[str, float]] | None = None,
                       vector: list[float] | None = None, max_parents: int | None = None) -> Retrieval:
        timings: dict[str, int] = {}
        t0 = time.perf_counter()
        if vector is None and self.embedder is not None:
            res = await self.embedder.embed([a.embed_text], kind="query")
            vector = res.vectors[0]
        timings["embed"] = int((time.perf_counter() - t0) * 1000)
        body, names = build_msearch(alias, a, vector, self.cfg, entity_modes)
        t1 = time.perf_counter()
        resp = await self.search.msearch(body=body, index=alias)
        timings["search"] = int((time.perf_counter() - t1) * 1000)
        hits = fuse(resp["responses"], names, self.cfg.rrf_k)
        if self.cfg.metadata_boost:
            metadata_boost(hits, a, self.cfg.rrf_k)
        candidates = hits[: self.cfg.rerank_candidates]
        t2 = time.perf_counter()
        outcome = await self.reranker.rerank(a, candidates)
        timings["rerank"] = int((time.perf_counter() - t2) * 1000)
        if outcome.scores is not None:
            for h, s in zip(candidates, outcome.scores, strict=True):
                h.rerank = s
            candidates.sort(key=lambda h: (-(h.rerank or 0.0), -h.rrf))
        final = mmr(candidates, self.cfg.final_children, self.cfg.mmr_lambda)
        contexts, timings["assemble"] = await assemble(self.search, alias, final,
                                                       max_parents or CONTEXT_PARENTS.get(a.intent, 5) or 5)
        cos1 = max((h.cos for h in hits if h.cos is not None), default=0.0)
        wanted = {v for _, v in a.entities} | set(a.codes)
        evidence = Evidence(
            cos1=cos1, lex=lexical_coverage(a, final), any_bm25=any(h.bm25_raw is not None or h.bm25_exp is not None for h in hits),
            scope=a.scope_hit, ent=bool(wanted) and any(wanted & set(h.entities) for h in final[:5]))
        timings["retrieval_total"] = int((time.perf_counter() - t0) * 1000)
        return Retrieval(final, contexts, evidence, timings, reranker=outcome.used, rerank_fallback=outcome.fallback_reason)

