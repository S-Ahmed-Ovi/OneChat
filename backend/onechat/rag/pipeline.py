"""The answer pipeline: analyse → retrieve → gate → prompt → stream → verify → cite.

Events (the widget protocol in Phase 5 uses the same shapes):
  {"type": "status", "stage": "searching" | "thinking" | "checking"}
  {"type": "delta", "text": "..."}
  {"type": "sources", "items": [{"id", "doc_id", "title", "section", "page", "url", "cited"}]}
  {"type": "done", "outcome": ..., "reply_lang": ..., "debug": {...}}       debug only when requested
  {"type": "error", "code": ..., "message": ...}                              then "done" with outcome "error"/"truncated"

Outcomes: answered · no_answer (model sentinel or failed exact-value check) · out_of_scope (gate refusal or model
sentinel) · smalltalk · error (nothing streamed) · truncated (stream broke after text started; never cacheable).
Caching layers (Phase 4) slot in before retrieval; the debug payload already has a "cache" field for them.
"""
from __future__ import annotations

import time
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from typing import Any

from ..llm.types import ChatRequest, Finished, StreamError, TextDelta
from . import messages as M
from .gate import GateConfig, decide
from .prompting import GUARDRAIL_VERSION, NO_ANSWER, build_request
from .query import Vocabulary, analyze
from .retrieve import Context, Retriever
from .verify import SENTINEL_HOLD, citations, could_become_sentinel, sentinel, verify_values

LlmStream = Callable[[ChatRequest], AsyncIterator[Any]]


@dataclass
class TenantRag:
    tenant_id: str
    alias: str
    company: str
    bot_name: str
    settings: dict = field(default_factory=dict)
    vocab: Vocabulary = field(default_factory=Vocabulary)
    system_prompt: str = ""          # the compiled assistant style (rag/style.py)
    style_draft: bool = False        # True when the playground is trying an unsaved style
    gate: GateConfig = field(default_factory=lambda: GateConfig(0.30, 0.80))
    default_reply: str = "bn"

    @property
    def entity_modes(self) -> dict[str, tuple[str, float]]:
        return {p.name: (p.mode, p.boost) for p in self.vocab.patterns}


@dataclass
class RunResult:
    """Filled while the run streams; read by callers after the final event (usage, persistence, eval)."""
    outcome: str = ""
    reply_lang: str = ""
    answer: str = ""
    sources: list[dict] = field(default_factory=list)
    contexts: list[Context] = field(default_factory=list)
    debug: dict = field(default_factory=dict)
    usage: dict = field(default_factory=dict)
    finish_reason: str | None = None
    verified: bool | None = None


class Pipeline:
    def __init__(self, retriever: Retriever, llm: LlmStream | None):
        self.retriever = retriever
        self.llm = llm

    async def run(self, rag: TenantRag, question: str, *, history: list[tuple[str, str]] | None = None,
                  previous_question: str | None = None, previous_reply: str | None = None, debug: bool = False,
                  result: RunResult | None = None, retrieval_only: bool = False,
                  vector: list[float] | None = None, analysis=None) -> AsyncIterator[dict]:
        res = result if result is not None else RunResult()
        t0 = time.perf_counter()
        timing: dict[str, int] = {}
        a = analysis or analyze(question, vocab=rag.vocab, previous_question=previous_question,
                                previous_reply=previous_reply if previous_reply in ("bn", "en") else None,  # type: ignore[arg-type]
                                default_reply=rag.default_reply if rag.default_reply in ("bn", "en") else "bn")  # type: ignore[arg-type]
        timing["analyze"] = int((time.perf_counter() - t0) * 1000)
        lang = a.language.reply
        res.reply_lang = lang
        dbg: dict[str, Any] = {**a.as_debug(), "cache": {"status": "off (Phase 4)"},
                               "prompt": {"guardrail": GUARDRAIL_VERSION, "style_draft": rag.style_draft}}

        def finish(outcome: str) -> dict:
            timing["total"] = int((time.perf_counter() - t0) * 1000)
            res.outcome = outcome
            dbg["timing_ms"] = timing
            res.debug = dbg
            ev: dict[str, Any] = {"type": "done", "outcome": outcome, "reply_lang": lang}
            if debug:
                ev["debug"] = dbg
            return ev

        def fixed(key: str) -> str:
            return M.render(key, lang, settings=rag.settings, bot_name=rag.bot_name, company=rag.company)

        if a.intent == "smalltalk":
            res.answer = fixed(M.smalltalk_key(question))
            yield {"type": "delta", "text": res.answer}
            yield {"type": "sources", "items": []}
            yield finish("smalltalk")
            return

        yield {"type": "status", "stage": "searching"}
        r = await self.retriever.retrieve(rag.alias, a, entity_modes=rag.entity_modes, vector=vector)
        timing.update(r.timings)
        res.contexts = r.contexts
        gate = decide(r.evidence, rag.gate)
        dbg["retrieval"] = {"hits": [h.debug() for h in r.hits], "reranker": r.reranker, "rerank_fallback": r.rerank_fallback,
                            "contexts": [c.source() for c in r.contexts]}
        dbg["gate"] = gate.debug(r.evidence)

        if retrieval_only:
            yield finish("retrieval_only" if gate.decision == "pass" else "out_of_scope")
            return
        if gate.decision == "refuse":
            res.answer = fixed("out_of_scope")
            yield {"type": "delta", "text": res.answer}
            yield {"type": "sources", "items": []}
            yield finish("out_of_scope")
            return
        if self.llm is None:
            raise RuntimeError("no LLM configured for a full run")

        req = build_request(contexts=r.contexts, question=a.original, reply_lang=lang, intent=a.intent,
                            max_tokens=a.max_tokens, history=history, tenant_system=rag.system_prompt)
        yield {"type": "status", "stage": "checking" if a.intent == "numeric_exact" else "thinking"}
        t_llm = time.perf_counter()
        buffered = a.intent == "numeric_exact"
        text = ""
        held = ""
        streamed = False
        first_ms: int | None = None
        error: str | None = None
        async for ev in self.llm(req):
            if isinstance(ev, TextDelta):
                if first_ms is None:
                    first_ms = int((time.perf_counter() - t_llm) * 1000)
                text += ev.text
                if buffered:
                    continue
                held += ev.text
                if not streamed and len(held) <= SENTINEL_HOLD + 4 and could_become_sentinel(held):
                    continue
                streamed = True
                yield {"type": "delta", "text": held}
                held = ""
            elif isinstance(ev, StreamError):
                error = ev.code
            elif isinstance(ev, Finished):
                dbg["llm_finish"] = ev.reason
                res.finish_reason = ev.reason
        timing["llm_first"] = first_ms if first_ms is not None else -1
        timing["llm_total"] = int((time.perf_counter() - t_llm) * 1000)
        dbg["llm"] = res.usage

        if error is not None:
            if streamed:
                res.answer = text
                yield {"type": "error", "code": "stream_interrupted", "message": fixed("busy")}
                yield finish("truncated")
            else:
                res.answer = fixed("busy")
                yield {"type": "error", "code": "providers_busy", "message": res.answer}
                yield finish("error")
            return

        s = sentinel(text)
        if s is not None:
            res.answer = fixed("no_answer" if s == NO_ANSWER else "out_of_scope")
            yield {"type": "delta", "text": res.answer}
            yield {"type": "sources", "items": []}
            yield finish("no_answer" if s == NO_ANSWER else "out_of_scope")
            return

        check = verify_values(text, r.contexts)
        res.verified = check.ok
        dbg["verify"] = {"ok": check.ok, "unsupported": check.unsupported, "checked": check.checked}
        cited, cleaned = citations(text, r.contexts)
        if buffered and not check.ok:
            res.answer = fixed("no_answer")
            yield {"type": "delta", "text": res.answer}
            yield {"type": "sources", "items": []}
            yield finish("no_answer")
            return
        if buffered:
            res.answer = cleaned
            yield {"type": "delta", "text": cleaned}
        else:
            if held:
                yield {"type": "delta", "text": held}
            res.answer = text
        shown = cited or r.contexts[:2]
        res.sources = [{**c.source(), "cited": c in cited} for c in shown]
        yield {"type": "sources", "items": res.sources}
        yield finish("answered")
