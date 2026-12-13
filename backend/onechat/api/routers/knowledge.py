"""/v1/tenants/{tenant_id}/… — playground, assistant style, glossary, entity patterns, documents, evaluation runs (Phase 2)."""
from __future__ import annotations

import json
import logging
import time
import uuid

from fastapi import APIRouter, Depends, Request, status
from fastapi.responses import StreamingResponse

from ...core import redis_keys
from ...core.errors import AppError, NotFound, RateLimited
from ...core.ratelimit import Limit
from ...core.redact import for_tenant
from ...db import queries_rag as R
from ...rag.query import Vocabulary, analyze
from ...services import knowledge
from ...services.context import AppContext
from ..deps import TenantAccess, active_tenant_admin, actor_for, get_ctx, tenant_access
from ..schemas import FaqIn, FaqPatch, FeedbackIn, GlossaryIn, PatternIn, PlaygroundIn, StyleIn

router = APIRouter(prefix="/tenants/{tenant_id}", tags=["knowledge"])
log = logging.getLogger("onechat.playground")
PLAYGROUND_LIMIT = Limit(limit=30, period_s=60, burst=10)


def _j(row: dict) -> dict:
    out = {}
    for k, v in row.items():
        if isinstance(v, uuid.UUID):
            v = str(v)
        elif isinstance(v, list) and v and isinstance(v[0], uuid.UUID):
            v = [str(x) for x in v]
        elif k in ("lint", "config", "metrics", "expected_facts") and isinstance(v, str):
            v = json.loads(v)
        out[k] = v
    return out


def _uuid(value: str) -> uuid.UUID:
    try:
        return uuid.UUID(value)
    except ValueError:
        raise NotFound() from None


def _sse(event: dict) -> bytes:
    return f"event: {event['type']}\ndata: {json.dumps(event, ensure_ascii=False, default=str)}\n\n".encode()


# ------------------------------------------------------------------------------------------- playground
@router.post("/playground/chat")
async def playground_chat(body: PlaygroundIn, request: Request, access: TenantAccess = Depends(active_tenant_admin),
                          ctx: AppContext = Depends(get_ctx)):
    """Server-sent events: meta, status, delta, sources, done (with the debug payload), or error."""
    rpm = ctx.settings.playground_rpm
    limit = PLAYGROUND_LIMIT if rpm == 30 else Limit(limit=rpm, period_s=60, burst=max(10, rpm // 3))
    decision = await ctx.limiter.hit(redis_keys.t(access.tenant_id, "rl", "playground"), limit,
                                     now_ms=int(time.time() * 1000))
    if not decision.allowed:
        raise RateLimited(decision.retry_after_s)
    stream = knowledge.playground_chat(
        ctx, access.tenant_id, question=body.question, conversation_id=body.conversation_id, draft_style=body.draft_style,
        reranker=body.reranker, actor=actor_for(request, access.caller),
        use_cache=body.use_cache)
    # Pull the first event before answering, so setup problems (no embedding model, bad draft) become a normal
    # error envelope instead of a broken stream.
    first = await stream.__anext__()
    rid = getattr(request.state, "request_id", None)

    async def events():
        yield _sse(for_tenant(first))
        try:
            async for ev in stream:
                yield _sse(for_tenant(ev))       # debug without model names, tokens or cost
        except AppError as exc:
            yield _sse({"type": "error", "code": exc.code, "message": exc.message, "request_id": rid})
        except Exception:
            log.exception("playground stream failed", extra={"tenant_id": str(access.tenant_id), "request_id": rid})
            yield _sse({"type": "error", "code": "internal_error", "message": "Something went wrong. Try again.",
                        "request_id": rid})

    return StreamingResponse(events(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


@router.post("/playground/analyze")
async def playground_analyze(body: PlaygroundIn, access: TenantAccess = Depends(active_tenant_admin),
                             ctx: AppContext = Depends(get_ctx)):
    """Language, intent, follow-up and query expansion for a question, without searching (cheap, no model calls)."""
    async with ctx.db.tenant(access.tenant_id) as tx:
        vocab = Vocabulary.from_rows(await tx.all(R.GLOSSARY_LIST_APP), await tx.all(R.PATTERNS_LIST_APP))
    return for_tenant(analyze(body.question, vocab=vocab).as_debug())


@router.post("/playground/messages/{message_id}/feedback", status_code=status.HTTP_204_NO_CONTENT)
async def playground_feedback(message_id: str, body: FeedbackIn, access: TenantAccess = Depends(active_tenant_admin),
                              ctx: AppContext = Depends(get_ctx)):
    """Rate a playground answer (1, 0 or -1) with an optional note."""
    await knowledge.feedback(ctx, access.tenant_id, _uuid(message_id), body.value, body.note)


# ------------------------------------------------------------------------------------------- assistant style
@router.get("/assistant-style")
async def get_style(access: TenantAccess = Depends(tenant_access), ctx: AppContext = Depends(get_ctx)):
    """The labelled style choices (tone, length, form of address, ...), their options and the instructions they make."""
    return await knowledge.get_style(ctx, access.tenant_id)


@router.put("/assistant-style")
async def put_style(body: StyleIn, request: Request, access: TenantAccess = Depends(active_tenant_admin),
                    ctx: AppContext = Depends(get_ctx)):
    """Save the style choices (a new settings version; cached answers retire)."""
    return await knowledge.save_style(ctx, access.tenant_id, body.style, expected_version=body.expected_version,
                                      actor=actor_for(request, access.caller))


# ------------------------------------------------------------------------------------------- glossary & patterns
@router.get("/glossary")
async def list_glossary(access: TenantAccess = Depends(tenant_access), ctx: AppContext = Depends(get_ctx)):
    """Glossary terms with English, Banglish and Bangla spellings."""
    async with ctx.db.tenant(access.tenant_id) as tx:
        return [_j(r) for r in await tx.all(R.GLOSSARY_LIST_APP)]


@router.put("/glossary")
async def put_glossary(body: GlossaryIn, request: Request, access: TenantAccess = Depends(active_tenant_admin),
                       ctx: AppContext = Depends(get_ctx)):
    """Create or update a glossary term (by its canonical form)."""
    return await knowledge.upsert_glossary(ctx, access.tenant_id, body.model_dump(), actor_for(request, access.caller))


@router.delete("/glossary/{term_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_glossary(term_id: str, request: Request, access: TenantAccess = Depends(active_tenant_admin),
                          ctx: AppContext = Depends(get_ctx)):
    """Delete a glossary term."""
    await knowledge.delete_glossary(ctx, access.tenant_id, _uuid(term_id), actor_for(request, access.caller))


@router.get("/entity-patterns")
async def list_patterns(access: TenantAccess = Depends(tenant_access), ctx: AppContext = Depends(get_ctx)):
    """Exact-match patterns (codes, SKUs) and their boost or filter effect."""
    async with ctx.db.tenant(access.tenant_id) as tx:
        return [_j(r) for r in await tx.all(R.PATTERNS_LIST_APP)]


@router.put("/entity-patterns")
async def put_pattern(body: PatternIn, request: Request, access: TenantAccess = Depends(active_tenant_admin),
                      ctx: AppContext = Depends(get_ctx)):
    """Create or update an exact-match pattern (regex is checked for safety)."""
    return await knowledge.upsert_pattern(ctx, access.tenant_id, body.model_dump(), actor_for(request, access.caller))


@router.delete("/entity-patterns/{pattern_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_pattern(pattern_id: str, request: Request, access: TenantAccess = Depends(active_tenant_admin),
                         ctx: AppContext = Depends(get_ctx)):
    """Delete a pattern."""
    await knowledge.delete_pattern(ctx, access.tenant_id, _uuid(pattern_id), actor_for(request, access.caller))


# ------------------------------------------------------------------------------------------- evaluation
@router.get("/eval/runs")
async def eval_runs(limit: int = 20, access: TenantAccess = Depends(tenant_access), ctx: AppContext = Depends(get_ctx)):
    """Evaluation runs against the workspace's gold questions."""
    async with ctx.db.tenant(access.tenant_id) as tx:
        return [_j(r) for r in await tx.all(R.EVAL_RUNS_LIST_APP, limit=max(1, min(limit, 100)))]


# ------------------------------------------------------------------------------------------- FAQs & cache (Phase 4)
@router.get("/faqs")
async def list_faqs(access: TenantAccess = Depends(tenant_access), ctx: AppContext = Depends(get_ctx)):
    """FAQs in Bangla and English, with aliases and translation source."""
    from ...services import faqs
    return await faqs.list_faqs(ctx, access.tenant_id)


@router.post("/faqs", status_code=status.HTTP_201_CREATED)
async def create_faq(body: FaqIn, request: Request, access: TenantAccess = Depends(active_tenant_admin),
                     ctx: AppContext = Depends(get_ctx)):
    """Add an FAQ; the missing language can be machine-translated on save."""
    from ...services import faqs
    data = body.model_dump(exclude={"translate_missing"})
    return await faqs.create(ctx, access.tenant_id, data, actor_for(request, access.caller),
                             translate_missing=body.translate_missing)


@router.patch("/faqs/{faq_id}")
async def update_faq(faq_id: str, body: FaqPatch, request: Request, access: TenantAccess = Depends(active_tenant_admin),
                     ctx: AppContext = Depends(get_ctx)):
    """Edit an FAQ (cached answers retire)."""
    from ...services import faqs
    data = body.model_dump(exclude_unset=True, exclude={"translate_missing"})
    return await faqs.update(ctx, access.tenant_id, _uuid(faq_id), data, actor_for(request, access.caller),
                             translate_missing=body.translate_missing)


@router.delete("/faqs/{faq_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_faq(faq_id: str, request: Request, access: TenantAccess = Depends(active_tenant_admin),
                     ctx: AppContext = Depends(get_ctx)):
    """Delete an FAQ."""
    from ...services import faqs
    await faqs.delete(ctx, access.tenant_id, _uuid(faq_id), actor_for(request, access.caller))


@router.post("/faqs/import")
async def import_faqs(request: Request, translate_missing: bool = True, access: TenantAccess = Depends(active_tenant_admin),
                      ctx: AppContext = Depends(get_ctx)):
    """CSV as the raw body (max 2 MB): question_en, question_bn, answer_en, answer_bn, aliases (| separated)."""
    from ...core.errors import ValidationFailed
    from ...services import faqs
    data = b""
    async for chunk in request.stream():
        data += chunk
        if len(data) > 2 * 1024 * 1024:
            raise ValidationFailed("The CSV is larger than 2 MB.", details={"field": "file"})
    return await faqs.import_csv(ctx, access.tenant_id, data, actor_for(request, access.caller),
                                 translate_missing=translate_missing)


@router.get("/cache/stats")
async def cache_stats(days: int = 7, access: TenantAccess = Depends(tenant_access), ctx: AppContext = Depends(get_ctx)):
    """Per-day questions, hits per layer (L0 FAQ, L1 exact, L2 semantic, L3 retrieval), hit rate, saved tokens and cost."""
    from ...services import cache_stats as CS
    return for_tenant(await CS.stats(ctx, access.tenant_id, days))
