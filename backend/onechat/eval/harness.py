"""Evaluation harness: build an evaluation index from a corpus, run every gold question through the real pipeline
(retrieval only, or full answers with the LLM), and report metrics.

Metrics (in-domain = questions that are not ``must_refuse``):
  recall_at_5            an expected document is among the top-5 retrieved chunks
  section_recall_at_5    … and the chunk's section path contains an expected section
  mrr_at_10              1 / rank of the first chunk from an expected document (0 beyond rank 10)
  false_refusal          in-domain questions refused by the pre-LLM gate (target ≤ 2 %)
  ood_refusal            out-of-domain questions refused by the gate (retrieval runs) or answered with a fallback
                         (answer runs)
  latency_ms             p50/p95/p99 per stage (embed, search, rerank, retrieval total, end to end)
Answer runs add: answer_correct (every expected fact appears, digits normalised), grounded (answered with at least one
valid citation and every number found in the excerpts), no_answer_rate, LLM first-token and total latency.
"""
from __future__ import annotations

import math
import statistics
import time
import uuid
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any

from ..rag import text as T
from ..rag.chunking import ChunkConfig, Chunker
from ..rag.embedding import Embedder
from ..rag.gate import GateConfig, calibrate
from ..rag.indexer import index_chunks
from ..rag.pipeline import Pipeline, RunResult, TenantRag
from ..rag.query import Vocabulary, analyze
from ..rag.rerank import GuardedReranker, LexicalReranker
from ..rag.retrieve import Evidence, RetrievalConfig, Retriever
from ..rag.tokens import TokenCounter
from ..search.mapping import EmbeddingSpec, index_body
from .baseline import BaselineRetriever, baseline_chunks
from .corpus import Corpus, GoldItem


@dataclass
class EvalConfig:
    pipeline: str = "v2"                     # v2 | baseline
    answers: bool = False
    gate: GateConfig | None = None           # None: always pass (pure retrieval numbers); set to measure refusals
    reranker: GuardedReranker | None = None
    chunk_config: ChunkConfig = field(default_factory=ChunkConfig)
    retrieval: RetrievalConfig = field(default_factory=RetrievalConfig)
    label: str = ""


def pctl(values: list[float], p: float) -> float | None:
    if not values:
        return None
    s = sorted(values)
    k = (len(s) - 1) * p / 100
    lo, hi = math.floor(k), math.ceil(k)
    return round(s[lo] + (s[hi] - s[lo]) * (k - lo), 1)


def _norm_fact(s: str) -> str:
    return T.search_form(s).replace(",", "")


async def build_eval_index(search, *, name: str, corpus: Corpus, embedder: Embedder, pipeline: str,
                           chunk_config: ChunkConfig, counter: TokenCounter | None = None) -> dict:
    """Create a fresh index ``name`` and index the corpus with the chosen pipeline's chunking. Returns stats."""
    if await search.indices.exists(index=name):
        await search.indices.delete(index=name)
    spec = EmbeddingSpec("eval", embedder.model_name, embedder.dimension)
    await search.indices.create(index=name, body=index_body(tenant_id="eval", generation=0, embedding=spec,
                                                            standard_analyzer=(pipeline == "baseline")))
    chunker = Chunker(chunk_config, counter) if pipeline == "v2" else None
    vocab = corpus.vocab if pipeline == "v2" else Vocabulary()
    stats = {"documents": 0, "children": 0, "parents": 0, "embed_ms": 0}
    t0 = time.perf_counter()
    for d in corpus.docs:
        doc_id = d.filename
        chunks = chunker.chunk(d.parsed, doc_id=doc_id) if chunker else baseline_chunks(d.parsed, doc_id=doc_id)
        r = await index_chunks(search, name, tenant_id="eval", doc_id=doc_id, doc_title=d.parsed.title,
                               source_type=d.parsed.source_type, chunks=chunks, embedder=embedder, vocab=vocab)
        stats["documents"] += 1
        stats["children"] += r.children
        stats["parents"] += r.parents
        stats["embed_ms"] += r.embed_ms
    await search.indices.refresh(index=name)
    stats["index_ms"] = int((time.perf_counter() - t0) * 1000)
    return stats


def _doc_titles(corpus: Corpus) -> dict[str, str]:
    """Gold sets name documents by title or file name; both map to the indexed doc title."""
    out = {}
    for d in corpus.docs:
        out[d.parsed.title] = d.parsed.title
        out[d.filename] = d.parsed.title
    return out


async def evaluate(search, index: str, corpus: Corpus, embedder: Embedder, cfg: EvalConfig, *, llm=None) -> dict:
    titles = _doc_titles(corpus)
    vocab = corpus.vocab if cfg.pipeline == "v2" else Vocabulary()
    gate = cfg.gate or GateConfig(-1.0, -1.0)
    rag = TenantRag(tenant_id="eval", alias=index, company="Acme Cloud", bot_name="Acme Assistant",
                    settings=corpus.tenant.get("settings", {}), vocab=vocab, gate=gate,
                    default_reply=(corpus.tenant.get("settings", {}).get("default_language") or "bn"))
    retriever = (Retriever(search, embedder, cfg.retrieval, cfg.reranker or GuardedReranker(LexicalReranker()))
                 if cfg.pipeline == "v2" else BaselineRetriever(search, embedder))
    pipeline = Pipeline(retriever, llm)  # type: ignore[arg-type]
    rows: list[dict[str, Any]] = []
    evidence: list[tuple[Evidence, bool]] = []
    for item in corpus.gold:
        res = RunResult()
        async for _ in pipeline.run(rag, item.q, previous_question=item.previous,
                                    previous_reply=analyze(item.previous).language.reply if item.previous else None,
                                    debug=True, result=res, retrieval_only=not cfg.answers):
            pass
        d = res.debug
        hits = (d.get("retrieval") or {}).get("hits", [])
        expected = {titles.get(x, x) for x in item.docs}
        rank = next((i for i, h in enumerate(hits[:10], 1) if h["doc"] in expected), None)
        top5 = hits[:5]
        sec_hit = any(h["doc"] in expected and (not item.sections or any(s in (h["section"] or "") for s in item.sections))
                      for h in top5)
        g = d.get("gate") or {}
        refused = g.get("decision") == "refuse"
        row: dict[str, Any] = {
            "q": item.q, "lang": item.lang, "category": item.category, "in_domain": item.in_domain,
            "rank": rank, "recall5": rank is not None and rank <= 5, "section5": sec_hit, "refused": refused,
            "top": [f"{h['doc']} > {h['section']}" for h in top5[:3]], "timing": d.get("timing_ms", {}),
            "evidence": {k: g.get(k) for k in ("cos1", "lex", "scope", "ent")} if g else None,
        }
        if g and cfg.pipeline == "v2" and smalltalk_safe(d):
            evidence.append((Evidence(g["cos1"] or 0.0, g["lex"] or 0.0, bool(g.get("any_bm25")), bool(g["scope"]),
                                      bool(g["ent"])), item.in_domain))
        if cfg.answers:
            row.update(_answer_checks(item, res))
        rows.append(row)
    metrics = summarize(rows, cfg)
    if evidence:
        cal = calibrate(evidence)
        metrics["calibration_suggestion"] = {"tau_low": cal.config.tau_low, "tau_high": cal.config.tau_high,
                                             "ood_refusal": round(cal.ood_refusal, 4), "false_refusal": round(cal.false_refusal, 4),
                                             "meets_2pct_cap": cal.false_refusal <= 0.02}
    return {"config": describe(cfg, embedder), "metrics": metrics, "per_question": rows}


def smalltalk_safe(debug: dict) -> bool:
    return debug.get("intent") != "smalltalk"


def _answer_checks(item: GoldItem, res: RunResult) -> dict:
    answer = _norm_fact(res.answer)
    facts_ok = all(_norm_fact(f) in answer for f in item.facts) if item.facts else None
    v = res.debug.get("verify") or {}
    cited = any(s.get("cited") for s in res.sources)
    t = res.debug.get("timing_ms", {})
    return {"outcome": res.outcome, "answer": res.answer[:400], "answer_correct": facts_ok,
            "grounded": res.outcome == "answered" and cited and bool(v.get("ok", False)),
            "llm_first_ms": t.get("llm_first"), "llm_total_ms": t.get("llm_total")}


def summarize(rows: list[dict], cfg: EvalConfig) -> dict:
    ins = [r for r in rows if r["in_domain"]]
    outs = [r for r in rows if not r["in_domain"]]

    def rate(xs: list[dict], key: str) -> float | None:
        return round(sum(bool(x[key]) for x in xs) / len(xs), 4) if xs else None

    m: dict[str, Any] = {
        "questions": len(rows), "in_domain": len(ins), "out_of_domain": len(outs),
        "recall_at_5": rate(ins, "recall5"), "section_recall_at_5": rate(ins, "section5"),
        "mrr_at_10": round(statistics.fmean(1 / r["rank"] if r["rank"] else 0.0 for r in ins), 4) if ins else None,
        "false_refusal": rate(ins, "refused") if cfg.gate else None,
        "ood_refusal": rate(outs, "refused") if cfg.gate else None,
    }
    lat = defaultdict(list)
    for r in rows:
        for k, v in (r.get("timing") or {}).items():
            if isinstance(v, int | float) and v >= 0:
                lat[k].append(v)
    m["latency_ms"] = {k: {"p50": pctl(v, 50), "p95": pctl(v, 95), "p99": pctl(v, 99)} for k, v in sorted(lat.items())}
    by_lang: dict[str, list[dict]] = defaultdict(list)
    by_cat: dict[str, list[dict]] = defaultdict(list)
    for r in ins:
        by_lang[r["lang"]].append(r)
        by_cat[r["category"]].append(r)
    m["recall_at_5_by_lang"] = {k: rate(v, "recall5") for k, v in sorted(by_lang.items())}
    m["recall_at_5_by_category"] = {k: rate(v, "recall5") for k, v in sorted(by_cat.items())}
    if cfg.answers:
        with_facts = [r for r in ins if r.get("answer_correct") is not None]
        m["answer_correct"] = rate(with_facts, "answer_correct")
        m["grounded"] = rate(ins, "grounded")
        m["no_answer_rate"] = round(sum(r["outcome"] == "no_answer" for r in ins) / len(ins), 4) if ins else None
        m["ood_refusal"] = round(sum(r["outcome"] in ("out_of_scope", "no_answer") for r in outs) / len(outs), 4) if outs else None
        m["false_refusal"] = round(sum(r["outcome"] in ("out_of_scope", "no_answer") for r in ins) / len(ins), 4) if ins else None
        llm_first = [r["llm_first_ms"] for r in rows if (r.get("llm_first_ms") or -1) >= 0]
        m["llm_first_token_ms"] = {"p50": pctl(llm_first, 50), "p95": pctl(llm_first, 95)}
    return m


def describe(cfg: EvalConfig, embedder: Embedder) -> dict:
    return {"pipeline": cfg.pipeline, "label": cfg.label, "answers": cfg.answers, "embedding_model": embedder.model_name,
            "embedding_dim": embedder.dimension, "reranker": (cfg.reranker.primary.name if cfg.reranker else "lexical")
            if cfg.pipeline == "v2" else "off",
            "gate": None if cfg.gate is None else {"tau_low": cfg.gate.tau_low, "tau_high": cfg.gate.tau_high,
                                                   "calibrated": cfg.gate.calibrated},
            "chunking": {"target": cfg.chunk_config.target_tokens, "hard_max": cfg.chunk_config.hard_max}
            if cfg.pipeline == "v2" else {"chars": 1000, "overlap": 150}}


def eval_index_name(tag: str) -> str:
    safe = "".join(c for c in tag.lower() if c.isalnum())[:20] or uuid.uuid4().hex[:8]
    return f"onechat_eval_{safe}"


REGRESSION_KEYS = ("recall_at_5", "section_recall_at_5", "mrr_at_10", "ood_refusal")


def check_regression(current: dict, expected: dict, tolerance: float = 0.02) -> list[str]:
    """``expected`` maps "<pipeline>.<metric>" to a floor (or "<pipeline>.false_refusal" to a ceiling)."""
    problems = []
    for key, floor in expected.items():
        pipe, metric = key.split(".", 1)
        value = (current.get(pipe) or {}).get("metrics", {}).get(metric)
        if value is None:
            problems.append(f"{key}: missing")
        elif metric == "false_refusal":
            if value > floor + tolerance:
                problems.append(f"{key}: {value} > {floor} (+{tolerance})")
        elif value < floor - tolerance:
            problems.append(f"{key}: {value} < {floor} (-{tolerance})")
    return problems
