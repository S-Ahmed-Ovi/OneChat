"""Tenant knowledge and answering: RAG configuration, assistant style, glossary, entity patterns, document indexing,
and the playground run. Every tenant read/write goes through the tenant's RLS transaction."""
from __future__ import annotations

import hashlib
import re
import time
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass

from ..core.errors import Conflict, NotFound, ServiceUnavailable, ValidationFailed
from ..core.ids import request_id as new_request_id
from ..core.ids import uuid7
from ..db import queries as Q
from ..db import queries_rag as R
from ..db.engine import jload
from ..llm.types import UsageRecord
from ..rag.chunking import ChunkConfig, Chunker
from ..rag.document import ParsedDocument
from ..rag.embedding import Embedder, OpenAICompatEmbedder, TEIEmbedder
from ..rag.gate import UNCALIBRATED, GateConfig
from ..rag.indexer import index_chunks
from ..rag.pipeline import Pipeline, RunResult, TenantRag
from ..rag.query import Vocabulary
from ..rag.rerank import GuardedReranker, HostedReranker, LexicalReranker, OnnxCrossEncoder
from ..rag.retrieve import RetrievalConfig, Retriever
from ..rag.style import compile_style, validate_style
from ..rag.style import options as style_options
from ..rag.tokens import counter_for
from ..search.resolver import alias_name
from . import audit
from .audit import Actor
from .providers import _decrypt, chain_for_tenant, usage_sink

_KEY_TTL_S = 300
_embedder_cache: dict[str, tuple[float, Embedder]] = {}
_onnx: OnnxCrossEncoder | None = None


# ------------------------------------------------------------------------------------------- configuration
@dataclass
class TenantSetup:
    rag: TenantRag
    row: dict
    embedder: Embedder
    reranker: GuardedReranker
    chunk_config: ChunkConfig


def gate_for(row: dict) -> GateConfig:
    if row.get("gate_tau_low") is not None and row.get("gate_tau_high") is not None:
        return GateConfig(float(row["gate_tau_low"]), float(row["gate_tau_high"]), calibrated=True)
    return UNCALIBRATED


def chunk_config_for(row: dict) -> ChunkConfig:
    limit = int(row.get("profile_max_input_tokens") or 512)
    hard = min(480, int(limit * 0.9))
    return ChunkConfig(target_tokens=min(380, hard), hard_max=hard, model_limit=limit)


async def embedder_for(ctx, row: dict) -> Embedder:
    if not row.get("profile_id"):
        raise ServiceUnavailable("This workspace has no embedding model yet.", code="no_embedding_profile")
    common = dict(model_name=row["profile_model"], dimension=int(row["profile_dimension"]),
                  query_prefix=row["query_prefix"] or "", passage_prefix=row["passage_prefix"] or "",
                  normalize=bool(row["profile_normalize"]))
    if row["profile_backend"] == "local_tei":
        return TEIEmbedder(ctx.http, base_url=row["profile_base_url"], **common)
    cache_key = f"{row['profile_id']}"
    hit = _embedder_cache.get(cache_key)
    if hit and time.monotonic() - hit[0] < _KEY_TTL_S:
        return hit[1]
    async with ctx.db.gateway() as gtx:
        keys = await gtx.all(Q.GW_KEYS, provider_ids=[row["profile_provider_id"]])
    if not keys:
        raise ServiceUnavailable("The embedding provider has no active API key.", code="no_embedding_key")
    emb = OpenAICompatEmbedder(ctx.http, base_url=row["profile_base_url"] or row["provider_base_url"],
                               api_key=await _decrypt(ctx, keys[0]), **common)
    _embedder_cache[cache_key] = (time.monotonic(), emb)
    return emb


async def reranker_for(ctx, mode: str) -> GuardedReranker:
    global _onnx
    s = ctx.settings
    timeout = s.rerank_timeout_ms / 1000
    if mode == "hosted" and s.rerank_url:
        key = ""
        if s.rerank_provider_id:
            async with ctx.db.gateway() as gtx:
                keys = await gtx.all(Q.GW_KEYS, provider_ids=[uuid.UUID(s.rerank_provider_id)])
            key = await _decrypt(ctx, keys[0]) if keys else ""
        return GuardedReranker(HostedReranker(ctx.http, url=s.rerank_url, model=s.rerank_model, api_key=key, wire=s.rerank_wire),
                               timeout_s=timeout)
    if mode == "local" and s.rerank_onnx_dir:
        try:
            _onnx = _onnx or OnnxCrossEncoder(s.rerank_onnx_dir)
            return GuardedReranker(_onnx, timeout_s=timeout)
        except Exception:  # model files or packages missing: lexical, and the playground shows which ran
            pass
    return GuardedReranker(LexicalReranker())


def _vocab(glossary: list[dict], patterns: list[dict]) -> Vocabulary:
    return Vocabulary.from_rows(glossary, patterns)


async def load_setup(ctx, tenant_id, *, draft_style: dict | None = None, reranker_mode: str | None = None) -> TenantSetup:
    """Everything one answer needs. ``draft_style`` (from the playground) replaces the saved style for this run only."""
    tid = uuid.UUID(str(tenant_id))
    async with ctx.db.tenant(tid) as tx:
        row = await tx.one(R.RAG_TENANT_APP)
        if row is None:
            raise NotFound("Workspace not found.")
        settings_row = await tx.one(R.SETTINGS_ACTIVE_APP)
        glossary = await tx.all(R.GLOSSARY_LIST_APP)
        patterns = await tx.all(R.PATTERNS_LIST_APP)
    settings = jload(settings_row["data"]) if settings_row else {}
    settings = settings or {}
    style = validate_style(draft_style) if draft_style is not None else settings.get("style")
    bot_name = settings.get("bot_name") or row["name"]
    rag = TenantRag(
        tenant_id=str(tid), alias=alias_name(tid), company=row["name"], bot_name=bot_name,
        settings=settings if draft_style is None else {**settings, "style": style}, vocab=_vocab(glossary, patterns),
        system_prompt=compile_style(style, bot_name=bot_name, company=row["name"]), style_draft=draft_style is not None,
        gate=gate_for(row), default_reply="bn" if (settings.get("default_language") or "bn") == "bn" else "en")
    return TenantSetup(rag, row, await embedder_for(ctx, row), await reranker_for(ctx, reranker_mode or row["reranker_mode"]),
                       chunk_config_for(row))


async def _bump_config(tx) -> dict:
    return await tx.one(Q.TENANT_BUMP_CONFIG_APP)


# ------------------------------------------------------------------------------------------- assistant style
async def get_style(ctx, tenant_id) -> dict:
    """The workspace's style choices, the available options and the instruction text they produce."""
    from .branding import get_settings
    s = await get_settings(ctx, tenant_id)
    async with ctx.db.tenant(uuid.UUID(str(tenant_id))) as tx:
        row = await tx.one(R.RAG_TENANT_APP)
    data = s["data"]
    company = row["name"] if row else ""
    return {"style": data["style"], "options": style_options(), "settings_version": s["version"],
            "preview": compile_style(data["style"], bot_name=data.get("bot_name") or company, company=company)}


async def save_style(ctx, tenant_id, style: dict, *, expected_version: int | None, actor: Actor) -> dict:
    from .branding import get_settings, save_settings
    clean = validate_style(style)
    current = await get_settings(ctx, tenant_id)
    await save_settings(ctx, tenant_id, {**current["data"], "style": clean}, expected_version=expected_version, actor=actor)
    return await get_style(ctx, tenant_id)


# ------------------------------------------------------------------------------------------- glossary & patterns
def _clean_list(values: list[str] | None, limit: int = 30) -> list[str]:
    out = []
    for v in values or []:
        v = " ".join(v.split())[:80]
        if v and v not in out:
            out.append(v)
    return out[:limit]


async def upsert_glossary(ctx, tenant_id, data: dict, actor: Actor) -> dict:
    canonical = " ".join((data.get("canonical") or "").split())
    if not canonical or len(canonical) > 80:
        raise ValidationFailed("Give the term (1–80 characters).", details={"field": "canonical"})
    params = dict(canonical=canonical, variants_en=_clean_list(data.get("variants_en")),
                  variants_roman=_clean_list(data.get("variants_roman")), variants_bn=_clean_list(data.get("variants_bn")),
                  expand_bn=(data.get("expand_bn") or "")[:300], expand_en=(data.get("expand_en") or "")[:300],
                  in_scope=bool(data.get("in_scope", True)))
    async with ctx.db.tenant(tenant_id) as tx:
        row = await tx.one(R.GLOSSARY_UPSERT_APP, **params)
        v = await _bump_config(tx)
        await audit.tenant_event(tx, actor, "glossary.saved", target_type="glossary_term", target_id=str(row["id"]))
    from .tenants import sync_versions
    await sync_versions(ctx, tenant_id, v["kb_version"], v["config_version"], v["cache_epoch"])
    return {k: (str(x) if isinstance(x, uuid.UUID) else x) for k, x in row.items()}


async def delete_glossary(ctx, tenant_id, term_id: uuid.UUID, actor: Actor) -> None:
    async with ctx.db.tenant(tenant_id) as tx:
        if await tx.one(R.GLOSSARY_DELETE_APP, id=term_id) is None:
            raise NotFound("Term not found.")
        v = await _bump_config(tx)
        await audit.tenant_event(tx, actor, "glossary.deleted", target_type="glossary_term", target_id=str(term_id))
    from .tenants import sync_versions
    await sync_versions(ctx, tenant_id, v["kb_version"], v["config_version"], v["cache_epoch"])


_NESTED_QUANTIFIER = re.compile(r"\((?:[^()\\]|\\.)*[+*](?:[^()\\]|\\.)*\)[+*{]")


def validate_pattern(data: dict) -> dict:
    name = (data.get("name") or "").strip()
    if not re.fullmatch(r"[a-z][a-z0-9_]{0,39}", name):
        raise ValidationFailed("Use a short lowercase name (letters, digits, underscore).", details={"field": "name"})
    kind = data.get("kind")
    pattern = data.get("pattern") or ""
    keywords = _clean_list(data.get("keywords"), 200)
    if kind == "regex":
        if not pattern or len(pattern) > 300:
            raise ValidationFailed("Give a pattern of up to 300 characters.", details={"field": "pattern"})
        if _NESTED_QUANTIFIER.search(pattern):
            raise ValidationFailed("Nested repetition like (a+)+ can make matching very slow. Simplify the pattern.",
                                   details={"field": "pattern"})
        try:
            re.compile(pattern)
        except re.error as exc:
            raise ValidationFailed(f"The pattern is not valid: {exc.msg}.", details={"field": "pattern"}) from None
    elif kind == "keywords":
        if not keywords:
            raise ValidationFailed("Give at least one keyword.", details={"field": "keywords"})
    else:
        raise ValidationFailed("kind must be regex or keywords.", details={"field": "kind"})
    mode = data.get("mode") or "boost"
    if mode not in ("boost", "filter"):
        raise ValidationFailed("mode must be boost or filter.", details={"field": "mode"})
    normalize = data.get("normalize") or "upper_nospace"
    if normalize not in ("upper_nospace", "lower", "none"):
        raise ValidationFailed("normalize must be upper_nospace, lower or none.", details={"field": "normalize"})
    boost = float(data.get("boost") or 2.0)
    if not 0 <= boost <= 10:
        raise ValidationFailed("boost must be between 0 and 10.", details={"field": "boost"})
    return dict(name=name, kind=kind, pattern=pattern, keywords=keywords, normalize=normalize, mode=mode, boost=boost,
                is_enabled=bool(data.get("is_enabled", True)))


async def upsert_pattern(ctx, tenant_id, data: dict, actor: Actor) -> dict:
    params = validate_pattern(data)
    async with ctx.db.tenant(tenant_id) as tx:
        row = await tx.one(R.PATTERN_UPSERT_APP, **params)
        v = await _bump_config(tx)
        await audit.tenant_event(tx, actor, "entity_pattern.saved", target_type="entity_pattern", target_id=params["name"])
    from .tenants import sync_versions
    await sync_versions(ctx, tenant_id, v["kb_version"], v["config_version"], v["cache_epoch"])
    return {k: (str(x) if isinstance(x, uuid.UUID) else x) for k, x in row.items()}


async def delete_pattern(ctx, tenant_id, pattern_id: uuid.UUID, actor: Actor) -> None:
    async with ctx.db.tenant(tenant_id) as tx:
        if await tx.one(R.PATTERN_DELETE_APP, id=pattern_id) is None:
            raise NotFound("Pattern not found.")
        v = await _bump_config(tx)
        await audit.tenant_event(tx, actor, "entity_pattern.deleted", target_type="entity_pattern", target_id=str(pattern_id))
    from .tenants import sync_versions
    await sync_versions(ctx, tenant_id, v["kb_version"], v["config_version"], v["cache_epoch"])


# ------------------------------------------------------------------------------------------- indexing
async def ingest_parsed(ctx, tenant_id, parsed: ParsedDocument, *, raw: bytes, filename: str, detected_type: str,
                        actor: Actor, setup: TenantSetup | None = None) -> dict:
    """Store the original, record the document, chunk, embed and index it, mark it ready, bump kb_version.
    Phase 3 runs the same steps in the worker with status tracking per stage."""
    tid = uuid.UUID(str(tenant_id))
    setup = setup or await load_setup(ctx, tid)
    sha = hashlib.sha256(raw).digest()
    async with ctx.db.tenant(tid) as tx:
        existing = await tx.one(R.DOCUMENT_BY_SHA_APP, sha256=sha)
    if existing:
        raise Conflict("This file is already in the knowledge base.", code="duplicate_document",
                       details={"document_id": str(existing["id"]), "title": existing["title"]})
    doc_id = uuid7()
    key = ctx.storage.key(tid, "uploads", f"{doc_id}-{re.sub(r'[^A-Za-z0-9._-]+', '_', filename)[:80]}")
    ctx.storage.write(tid, key, iter([raw]), len(raw) + 1)
    async with ctx.db.tenant(tid) as tx:
        await tx.run(R.DOCUMENT_INSERT_APP, id=doc_id, title=parsed.title[:300], source_type="upload",
                     original_filename=filename, detected_type=detected_type, size_bytes=len(raw), sha256=sha, storage_key=key,
                     created_by=uuid.UUID(actor.user_id) if actor.user_id else None)
    try:
        chunker = Chunker(setup.chunk_config, counter_for(setup.row["profile_model"]))
        chunks = chunker.chunk(parsed, doc_id=str(doc_id))
        result = await index_chunks(ctx.search, setup.rag.alias, tenant_id=str(tid), doc_id=str(doc_id), doc_title=parsed.title,
                                    source_type=parsed.source_type, chunks=chunks, embedder=setup.embedder,
                                    vocab=setup.rag.vocab, kb_version=int(setup.row["kb_version"]) + 1, url=parsed.url,
                                    refresh="wait_for")
    except Exception as exc:
        async with ctx.db.tenant(tid) as tx:
            await tx.run(R.DOCUMENT_FAILED_APP, id=doc_id, reason=f"Indexing failed ({type(exc).__name__}).")
        raise
    langs = sorted({c.language for c in chunks if c.kind == "child" and c.language in ("bn", "en", "mixed")})
    pages = [c.page_end or c.page for c in chunks if (c.page_end or c.page)]
    async with ctx.db.tenant(tid) as tx:
        await tx.run(R.DOCUMENT_READY_APP, id=doc_id, chunk_count=result.children, token_count=result.tokens,
                     page_count=max(pages) if pages else None, languages=langs,
                     generation=int(setup.row["index_generation"] or 1), kb_version=int(setup.row["kb_version"]) + 1)
        v = await tx.one(R.TENANT_BUMP_KB_APP)
        await audit.tenant_event(tx, actor, "document.indexed", target_type="document", target_id=str(doc_id))
    from .tenants import sync_versions
    await sync_versions(ctx, tid, v["kb_version"], v["config_version"], v["cache_epoch"])
    return {"document_id": str(doc_id), "title": parsed.title, "children": result.children, "parents": result.parents,
            "tokens": result.tokens, "embed_ms": result.embed_ms, "languages": langs}


# ------------------------------------------------------------------------------------------- answering
def make_pipeline(ctx, setup: TenantSetup, *, request_id: str, channel: str, result: RunResult, chain=None) -> Pipeline:
    chain_holder: dict = {"chain": chain} if chain is not None else {}
    sink = usage_sink(ctx, channel=channel)

    async def on_usage(record: UsageRecord) -> None:
        from ..core import metrics
        metrics.LLM_CALLS.inc(record.outcome)
        metrics.LLM_SECONDS.observe((record.latency_ms or 0) / 1000)
        result.usage = {"model_id": record.model_id, "tokens_in": record.tokens_in, "tokens_cached_in": record.tokens_cached_in,
                        "tokens_out": record.tokens_out, "cost_usd_est": round(record.cost_micros / 1_000_000, 6),
                        "latency_ms": record.latency_ms, "ttft_ms": record.ttft_ms, "attempts": record.attempts,
                        "outcome": record.outcome}
        await sink(record)

    def llm(req):
        async def gen():
            chain = chain_holder.get("chain")
            if chain is None:
                chain = chain_holder["chain"] = await chain_for_tenant(ctx, setup.rag.tenant_id)
            if not chain:
                from ..llm.types import StreamError
                yield StreamError("providers_busy", False)
                return
            async for ev in ctx.gateway.stream(chain, req, request_id=request_id, tenant_id=setup.rag.tenant_id,
                                               on_usage=on_usage):
                yield ev
        return gen()

    retriever = Retriever(ctx.search, setup.embedder, RetrievalConfig(), setup.reranker)
    return Pipeline(retriever, llm)


_singleflights: dict[int, object] = {}


def singleflight_for(ctx):
    """One SingleFlight per process and cache store, so concurrent identical questions in this process merge."""
    from ..cache.singleflight import SingleFlight
    key = id(ctx.cache)
    if key not in _singleflights:
        _singleflights[key] = SingleFlight(ctx.cache)
    return _singleflights[key]


async def cache_setup(ctx, setup: TenantSetup, *, enabled: bool):
    """Cache context (versions, model, embedding model) and policy (TTL, thresholds) for one request."""
    from ..cache.answer import CacheContext, CachePolicy, default_thresholds
    from ..cache.keys import Versions
    from ..db import queries_cache as QC
    tid = setup.rag.tenant_id
    chain = await chain_for_tenant(ctx, tid)
    async with ctx.db.tenant(uuid.UUID(tid)) as tx:
        th = await tx.one(QC.CACHE_THRESHOLDS_APP)
    d_faq, d_l2 = default_thresholds((th or {}).get("model_name") or "")
    tau_faq = float(th["cache_tau_faq"] or d_faq) if th else d_faq
    tau_l2 = float(th["cache_tau_l2"] or d_l2) if th else d_l2
    tenant_cfg = setup.rag.settings.get("cache") or {}
    tau_faq = max(tau_faq, float(tenant_cfg.get("tau_faq") or 0))        # workspaces may only be stricter
    tau_l2 = max(tau_l2, float(tenant_cfg.get("tau_l2") or 0))
    policy = CachePolicy(enabled=enabled and tenant_cfg.get("enabled", True) is not False,
                         answer_ttl_s=int(th["answer_cache_ttl_s"]) if th else 86400, tau_faq=tau_faq, tau_l2=tau_l2)
    row = setup.row
    cc = CacheContext(tenant_id=tid, versions=Versions(int(row["kb_version"]), int(row["config_version"]), int(row["cache_epoch"])),
                      model_id=chain[0].model_id if chain else "none", embed_model=row["profile_model"],
                      generation=int(row["index_generation"] or 1))
    return cc, policy, chain


def faq_loader(ctx, tid):
    from ..db import queries_cache as QC

    async def load() -> list[dict]:
        async with ctx.db.tenant(uuid.UUID(str(tid))) as tx:
            return [f for f in await tx.all(QC.FAQS_ALL_APP) if f["is_enabled"]]
    return load


async def playground_chat(ctx, tenant_id, *, question: str, conversation_id: str | None, reranker: str | None,
                          actor: Actor, draft_style: dict | None = None, use_cache: bool = True) -> AsyncIterator[dict]:
    """Run the real (cached) answer path with debug output; persist the turn as a playground conversation.
    Runs with an unsaved style or a reranker override never read or write the cache."""
    from ..cache.answer import AnswerService, Outcome
    tid = uuid.UUID(str(tenant_id))
    question = question.strip()
    if not question or len(question) > 2000:
        raise ValidationFailed("Ask a question of 1–2000 characters.", details={"field": "question"})
    setup = await load_setup(ctx, tid, draft_style=draft_style, reranker_mode=reranker)
    history: list[tuple[str, str]] = []
    prev_q = prev_lang = None
    conv = uuid.UUID(conversation_id) if conversation_id else None
    async with ctx.db.tenant(tid) as tx:
        if conv:
            rows = list(reversed(await tx.all(R.MESSAGES_RECENT_APP, conversation_id=conv, limit=8)))
            history = [(r["role"], r["content"]) for r in rows]
            last_user = next((r for r in reversed(rows) if r["role"] == "user"), None)
            last_bot = next((r for r in reversed(rows) if r["role"] == "assistant"), None)
            prev_q = last_user["content"] if last_user else None
            prev_lang = last_bot["reply_lang"] if last_bot else None
            if not rows:
                conv = None
        if conv is None:
            conv = uuid7()
            await tx.run(R.CONVERSATION_INSERT_APP, id=conv, channel="playground", reply_lang=None)
    rid = new_request_id()
    drafts = draft_style is not None or reranker is not None
    cc, policy, chain = await cache_setup(ctx, setup, enabled=use_cache and not drafts)
    out = Outcome()
    pipeline = make_pipeline(ctx, setup, request_id=rid, channel="playground", result=out.result, chain=chain)
    svc = AnswerService(ctx.cache, singleflight_for(ctx))
    yield {"type": "meta", "conversation_id": str(conv), "request_id": rid}
    t0 = time.perf_counter()
    first_ms: int | None = None
    async for ev in svc.answer(pipeline, setup.rag, cc, policy, question, history=history, previous_question=prev_q,
                               previous_reply=prev_lang, debug=True, load_faqs=faq_loader(ctx, tid), outcome=out):
        if ev["type"] == "delta" and first_ms is None:
            first_ms = int((time.perf_counter() - t0) * 1000)
        if ev["type"] == "done":
            result = out.result
            dbg = ev.setdefault("debug", {})
            dbg["llm"] = result.usage or None
            dbg["embedding_model"] = setup.row["profile_model"]
            dbg["drafts"] = {"style": draft_style is not None}
            dbg.setdefault("cache", {"layer": out.layer, "bypass": out.bypass})
            dbg["cache"]["policy"] = {"enabled": policy.enabled, "tau_faq": policy.tau_faq, "tau_l2": policy.tau_l2,
                                      "ttl_s": policy.answer_ttl_s}
            intent = dbg.get("intent")
            detected = (dbg.get("lang") or {}).get("detected")
            from ..core import metrics
            from .widget import _persist
            metrics.ANSWERS.inc("playground", result.outcome, str(out.layer is not None).lower())
            metrics.ANSWER_SECONDS.observe(time.perf_counter() - t0, "playground", str(out.layer is not None).lower())
            async with ctx.db.tenant(tid) as tx:
                mid = await _persist(tx, conv, question=question, answer=result.answer, outcome=result.outcome,
                                     reply_lang=result.reply_lang, detected=detected, intent=intent, layer=out.layer,
                                     sources=result.sources, latency_ms=int((time.perf_counter() - t0) * 1000),
                                     first_ms=first_ms, usage=result.usage or {}, channel="playground")
            ev["message_id"] = str(mid)
        yield ev


async def feedback(ctx, tenant_id, message_id: uuid.UUID, value: int, note: str | None) -> None:
    if value not in (-1, 0, 1):
        raise ValidationFailed("feedback must be -1, 0 or 1.", details={"field": "value"})
    async with ctx.db.tenant(tenant_id) as tx:
        if await tx.one(R.MESSAGE_FEEDBACK_APP, id=message_id, feedback=value, note=(note or "")[:500] or None) is None:
            raise NotFound("Message not found.")

