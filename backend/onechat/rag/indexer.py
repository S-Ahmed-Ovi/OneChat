"""Chunks → index documents → bulk write. Used by the demo seeder and evaluation now, and by the Phase 3 worker.

Children carry the embedding; parents do not (they are fetched by id for small-to-big). Chunk ids are
deterministic (``<doc_id>:c<seq>`` / ``<doc_id>:p<n>``), and a re-index first deletes the document's previous
chunks, so a shorter new version never leaves stale chunks behind.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime

from . import text as T
from .chunking import Chunk
from .embedding import Embedder
from .query import Vocabulary, extract_entities


@dataclass(frozen=True)
class IndexResult:
    children: int
    parents: int
    tokens: int
    embed_ms: int


def chunk_entities(chunk: Chunk, vocab: Vocabulary) -> list[str]:
    values = list(chunk.codes)
    for _, v in extract_entities(chunk.body, vocab):
        if v not in values:
            values.append(v)
    return values


async def index_chunks(search, alias: str, *, tenant_id: str, doc_id: str, doc_title: str, source_type: str,
                       chunks: list[Chunk], embedder: Embedder, vocab: Vocabulary | None = None, kb_version: int = 1,
                       url: str | None = None, refresh: bool | str = False) -> IndexResult:
    vocab = vocab or Vocabulary()
    children = [c for c in chunks if c.kind == "child"]
    emb = await embedder.embed([c.text for c in children], kind="passage") if children else None
    vectors = dict(zip([c.chunk_id for c in children], emb.vectors if emb else [], strict=True))
    now = datetime.now(UTC).isoformat()
    await search.delete_by_query(index=alias, body={"query": {"term": {"doc_id": doc_id}}}, refresh=True, conflicts="proceed")
    actions: list[dict] = []
    for c in chunks:
        doc = {
            "kind": c.kind, "tenant_id": tenant_id, "doc_id": doc_id, "chunk_id": c.chunk_id, "parent_id": c.parent_id,
            "seq": c.seq, "source_type": source_type, "doc_title": doc_title, "section_path": " > ".join(c.section_path),
            "context_header": c.context_header, "text": c.text, "entities": chunk_entities(c, vocab), "numbers": c.numbers,
            "page": c.page, "page_end": c.page_end, "sheet": c.sheet, "url": url, "language": c.language,
            "content_hash": T.content_hash(c.text), "token_count": c.token_count, "kb_version": kb_version, "created_at": now,
        }
        if c.kind == "child":
            doc["embedding"] = vectors[c.chunk_id]
        actions += [{"index": {"_index": alias, "_id": c.chunk_id}}, doc]
    if actions:
        resp = await search.bulk(body=actions, refresh=refresh)
        if resp.get("errors"):
            failed = [i for i in resp.get("items", []) if any(v.get("status", 200) >= 300 for v in i.values())]
            raise RuntimeError(f"{len(failed)} chunks failed to index")
    return IndexResult(len(children), len(chunks) - len(children), sum(c.token_count for c in children),
                       emb.latency_ms if emb else 0)
