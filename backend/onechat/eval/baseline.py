"""The previous pipeline's retrieval configuration, reproduced so before/after numbers come from the same gold set,
corpus and harness. Values come from the previous code's settings:

* chunks: 1,000 characters with 150 characters of overlap, no context header, no parent sections;
* embedding: sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2 (128-token limit, no prefixes) — pass it as
  the embedder when running against the real stack;
* index: OpenSearch ``standard`` analyzer on text fields;
* query: the user's text as typed (no glossary expansion, no transliteration, no follow-up resolution);
  kNN k=20 plus ``multi_match`` best_fields over text and section path (boost 2.5), minimum_should_match 30 %;
* fusion: RRF k=60, top 5 chunks; reranker off (its default); no pre-LLM confidence gate.

What is not reproduced: the previous code's LLM-side prompts and its post-retrieval heuristics. The comparison is
about retrieval and gating, which is what this phase changes.
"""
from __future__ import annotations

import time

from ..rag import text as T
from ..rag.chunking import Chunk, chunk_language
from ..rag.document import ParsedDocument
from ..rag.query import QueryAnalysis
from ..rag.retrieve import Evidence, Retrieval, assemble, fuse

CHUNK_CHARS = 1000
OVERLAP_CHARS = 150
KNN_K = 20
TOP_K = 5


def baseline_chunks(doc: ParsedDocument, *, doc_id: str) -> list[Chunk]:
    """Character windows over the document text, keeping the nearest heading as the section (as the old store did)."""
    pieces: list[tuple[str, str]] = []
    heading = ""
    for b in doc.blocks:
        if b.kind == "heading":
            heading = b.text
            continue
        if b.kind == "table":
            body = "\n".join([" | ".join(b.header)] + [" | ".join(r) for r in b.rows])
        else:
            body = b.text
        pieces.append((heading, body))
    out: list[Chunk] = []
    buf, section = "", ""
    seq = 0

    def emit(text: str, sec: str) -> None:
        nonlocal seq
        out.append(Chunk(chunk_id=f"{doc_id}:c{seq}", kind="child", seq=seq, text=text, body=text, context_header="",
                         section_path=[sec] if sec else [], page=None, page_end=None, sheet=None, token_count=0,
                         language=chunk_language(text), numbers=T.numbers(text), codes=T.codes(text)))
        seq += 1

    for sec, body in pieces:
        if not buf:
            section = sec
        buf = f"{buf}\n{body}".strip()
        while len(buf) > CHUNK_CHARS:
            emit(buf[:CHUNK_CHARS], section)
            buf = buf[CHUNK_CHARS - OVERLAP_CHARS:]
            section = sec
    if buf.strip():
        emit(buf, section)
    return out


class BaselineRetriever:
    """Same return type as rag.retrieve.Retriever so the harness and pipeline treat both alike."""

    def __init__(self, search, embedder):
        self.search, self.embedder = search, embedder

    async def retrieve(self, alias: str, a: QueryAnalysis, *, entity_modes=None, vector=None, max_parents=None) -> Retrieval:
        t0 = time.perf_counter()
        query_text = T.clean(a.original)
        vec = (await self.embedder.embed([query_text], kind="query")).vectors[0]
        embed_ms = int((time.perf_counter() - t0) * 1000)
        body = [
            {"index": alias}, {"size": KNN_K, "_source": {"excludes": ["embedding"]},
                               "query": {"knn": {"embedding": {"vector": vec, "k": KNN_K, "filter": {"term": {"kind": "child"}}}}}},
            {"index": alias}, {"size": KNN_K, "_source": {"excludes": ["embedding"]}, "query": {"bool": {
                "filter": [{"term": {"kind": "child"}}],
                "must": [{"multi_match": {"query": query_text, "type": "best_fields", "fields": ["text", "section_path^2.5"],
                                          "minimum_should_match": "30%"}}]}}},
        ]
        t1 = time.perf_counter()
        resp = await self.search.msearch(body=body, index=alias)
        search_ms = int((time.perf_counter() - t1) * 1000)
        hits = fuse(resp["responses"], ["knn", "bm25_raw"], 60)[:TOP_K]
        contexts, assemble_ms = await assemble(self.search, alias, hits, TOP_K)
        cos1 = max((h.cos for h in hits if h.cos is not None), default=0.0)
        timings = {"embed": embed_ms, "search": search_ms, "rerank": 0, "assemble": assemble_ms,
                   "retrieval_total": int((time.perf_counter() - t0) * 1000)}
        return Retrieval(hits, contexts, Evidence(cos1, 1.0, bool(hits), False, False), timings, reranker="off")
