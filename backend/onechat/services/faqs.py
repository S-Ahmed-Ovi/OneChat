"""FAQ management. An FAQ is authoritative tenant content, used two ways:
* L0 cache: exact and semantic matches answer instantly in the user's language (no retrieval, no LLM).
* Knowledge: each FAQ is also indexed as a small document (doc_id ``faq:<id>``), so retrieval can use it for
  questions that only partly match.
A missing language side is translated once at save time with the workspace's model (numbers, codes and URLs must
survive unchanged, or the translation is discarded) and marked ``translated_from``. Every change bumps kb_version.
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import logging
import uuid

from ..core.errors import Conflict, NotFound, ValidationFailed
from ..core.ids import request_id, uuid7
from ..db import queries_cache as QC
from ..db import queries_rag as R
from ..llm.types import ChatRequest, Message, TextDelta
from ..rag import text as T
from ..rag.chunking import Chunker
from ..rag.document import Block, ParsedDocument
from ..rag.indexer import index_chunks
from . import audit
from .audit import Actor

log = logging.getLogger("onechat.faqs")
MAX_FAQS_PER_IMPORT = 2000
FIELDS = ("question_bn", "question_en", "answer_bn", "answer_en")


def _clean(data: dict) -> dict:
    out = {k: (T.clean(data.get(k) or "") or None) for k in FIELDS}
    for k in FIELDS:
        limit = 500 if k.startswith("question") else 4000
        if out[k] and len(out[k]) > limit:
            raise ValidationFailed(f"{k.replace('_', ' ').capitalize()} is longer than {limit} characters.", details={"field": k})
    if not (out["question_bn"] or out["question_en"]):
        raise ValidationFailed("Give the question in Bangla or English.", details={"field": "question_en"})
    if not (out["answer_bn"] or out["answer_en"]):
        raise ValidationFailed("Give the answer in Bangla or English.", details={"field": "answer_en"})
    aliases = []
    for a in data.get("aliases") or []:
        a = T.clean(a)[:300]
        if a and a not in aliases:
            aliases.append(a)
    out["aliases"] = aliases[:30]
    out["is_enabled"] = bool(data.get("is_enabled", True))
    out["sort_order"] = int(data.get("sort_order") or 0)
    return out


def content_hash(f: dict) -> bytes:
    return hashlib.sha256(json.dumps([T.search_form(f.get(k) or "") for k in FIELDS], ensure_ascii=False).encode()).digest()


TRANSLATE_PROMPT = ("Translate the user's text from {src} to {dst} for a customer-support FAQ. Output only the translation. "
                    "Keep every number, price, date, code, URL, email address and product name exactly as written. "
                    "Write Bangla in Bangla script.")


async def translate(ctx, tenant_id, text: str, src: str, dst: str) -> str | None:
    """One-off translation with the workspace's model chain. Returns None if unavailable or if numbers changed."""
    from .providers import chain_for_tenant, usage_sink
    names = {"bn": "Bangla", "en": "English"}
    try:
        chain = await chain_for_tenant(ctx, str(tenant_id))
        if not chain:
            return None
        req = ChatRequest(messages=(Message("system", TRANSLATE_PROMPT.format(src=names[src], dst=names[dst])),
                                    Message("user", text)), max_tokens=min(2000, 50 + len(text) * 3), temperature=0.0)
        parts = []
        async for ev in ctx.gateway.stream(chain, req, request_id=request_id(), tenant_id=str(tenant_id),
                                           on_usage=usage_sink(ctx, kind="chat", channel=None)):
            if isinstance(ev, TextDelta):
                parts.append(ev.text)
        out = T.clean("".join(parts))
    except Exception:
        log.warning("faq translation failed", extra={"tenant_id": str(tenant_id)})
        return None
    if not out or sorted(T.numbers(out)) != sorted(T.numbers(text)):
        return None
    return out


async def _fill_translations(ctx, tid, f: dict, *, translate_missing: bool) -> tuple[dict, list[str]]:
    warnings: list[str] = []
    f["translated_from"] = None
    if not translate_missing:
        return f, warnings
    for src, dst in (("en", "bn"), ("bn", "en")):
        missing = [k for k in ("question", "answer") if not f[f"{k}_{dst}"] and f[f"{k}_{src}"]]
        if not missing:
            continue
        for k in missing:
            t = await translate(ctx, tid, f[f"{k}_{src}"], src, dst)
            if t is None:
                warnings.append(f"The {k} could not be translated to {'Bangla' if dst == 'bn' else 'English'} automatically; "
                                f"add it yourself so {'Bangla' if dst == 'bn' else 'English'} questions get this answer.")
            else:
                f[f"{k}_{dst}"] = t
                f["translated_from"] = src
    return f, warnings


def faq_document(f: dict) -> ParsedDocument:
    blocks: list[Block] = []
    for lang in ("en", "bn"):
        q, a = f.get(f"question_{lang}"), f.get(f"answer_{lang}")
        if q and a:
            blocks += [Block("heading", q, level=2), Block("para", a)]
    title = f.get("question_en") or f.get("question_bn") or "FAQ"
    doc = ParsedDocument(title="FAQ: " + title[:200], blocks=blocks)
    doc.source_type = "faq"
    return doc


async def _index(ctx, tid, f: dict) -> None:
    from .knowledge import load_setup
    setup = await load_setup(ctx, tid)
    doc_id = f"faq:{f['id']}"
    if not f["is_enabled"]:
        await ctx.search.delete_by_query(index=setup.rag.alias, body={"query": {"term": {"doc_id": doc_id}}}, refresh=True,
                                         conflicts="proceed")
        return
    chunks = Chunker(setup.chunk_config).chunk(faq_document(f), doc_id=doc_id)
    await index_chunks(ctx.search, setup.rag.alias, tenant_id=str(tid), doc_id=doc_id, doc_title=faq_document(f).title,
                       source_type="faq", chunks=chunks, embedder=setup.embedder, vocab=setup.rag.vocab, refresh="wait_for")


async def _bump(ctx, tid) -> None:
    async with ctx.db.tenant(tid) as tx:
        v = await tx.one(R.TENANT_BUMP_KB_APP)
    from .tenants import sync_versions
    await sync_versions(ctx, tid, v["kb_version"], v["config_version"], v["cache_epoch"])


def _out(row: dict) -> dict:
    return {k: (str(v) if isinstance(v, uuid.UUID) else v) for k, v in row.items()}


async def list_faqs(ctx, tenant_id) -> list[dict]:
    async with ctx.db.tenant(tenant_id) as tx:
        return [_out(r) for r in await tx.all(QC.FAQS_ALL_APP)]


async def create(ctx, tenant_id, data: dict, actor: Actor, *, source: str = "manual", translate_missing: bool = True,
                 bump: bool = True) -> dict:
    tid = uuid.UUID(str(tenant_id))
    f, warnings = await _fill_translations(ctx, tid, _clean(data), translate_missing=translate_missing)
    h = content_hash(f)
    async with ctx.db.tenant(tid) as tx:
        if await tx.one(QC.FAQ_BY_HASH_APP, content_hash=h):
            raise Conflict("This FAQ already exists.", code="duplicate_faq")
        row = await tx.one(QC.FAQ_CREATE_APP, id=uuid7(), source=source, content_hash=h,
                           created_by=uuid.UUID(actor.user_id) if actor.user_id else None, **f)
        await audit.tenant_event(tx, actor, "faq.created", target_type="faq", target_id=str(row["id"]))
    await _index(ctx, tid, row)
    if bump:
        await _bump(ctx, tid)
    return _out(row) | {"warnings": warnings}


async def update(ctx, tenant_id, faq_id: uuid.UUID, data: dict, actor: Actor, *, translate_missing: bool = True) -> dict:
    tid = uuid.UUID(str(tenant_id))
    async with ctx.db.tenant(tid) as tx:
        cur = await tx.one(QC.FAQ_GET_APP, id=faq_id)
    if cur is None:
        raise NotFound("FAQ not found.")
    merged = {**{k: cur[k] for k in (*FIELDS, "aliases", "is_enabled", "sort_order")}, **data}
    # a side that was machine-translated is re-translated when the other side changes, unless the admin set it now
    if cur["translated_from"]:
        dst = "bn" if cur["translated_from"] == "en" else "en"
        for k in ("question", "answer"):
            if f"{k}_{dst}" not in data:
                merged[f"{k}_{dst}"] = None
    f, warnings = await _fill_translations(ctx, tid, _clean(merged), translate_missing=translate_missing)
    async with ctx.db.tenant(tid) as tx:
        row = await tx.one(QC.FAQ_UPDATE_APP, id=faq_id, content_hash=content_hash(f), **f)
        await audit.tenant_event(tx, actor, "faq.updated", target_type="faq", target_id=str(faq_id))
    await _index(ctx, tid, row)
    await _bump(ctx, tid)
    return _out(row) | {"warnings": warnings}


async def delete(ctx, tenant_id, faq_id: uuid.UUID, actor: Actor) -> None:
    tid = uuid.UUID(str(tenant_id))
    async with ctx.db.tenant(tid) as tx:
        if await tx.one(QC.FAQ_DELETE_APP, id=faq_id) is None:
            raise NotFound("FAQ not found.")
        await audit.tenant_event(tx, actor, "faq.deleted", target_type="faq", target_id=str(faq_id))
    from ..search.resolver import alias_name
    await ctx.search.delete_by_query(index=alias_name(tid), body={"query": {"term": {"doc_id": f"faq:{faq_id}"}}},
                                     refresh=True, conflicts="proceed")
    await _bump(ctx, tid)


async def import_csv(ctx, tenant_id, data: bytes, actor: Actor, *, translate_missing: bool = True) -> dict:
    """CSV with a header row: question_en, question_bn, answer_en, answer_bn, aliases ("|"-separated). Any subset of the
    language columns is fine as long as each row has one question and one answer."""
    from ..ingest.parsers import decode_text
    reader = csv.DictReader(io.StringIO(decode_text(data)))
    cols = {c.strip().lower() for c in (reader.fieldnames or [])}
    if not cols & {"question_en", "question_bn"} or not cols & {"answer_en", "answer_bn"}:
        raise ValidationFailed("The CSV needs question_en or question_bn, and answer_en or answer_bn columns.",
                               details={"field": "file"})
    created, skipped, errors = 0, 0, []
    for n, raw in enumerate(reader, 2):
        if n - 1 > MAX_FAQS_PER_IMPORT:
            errors.append(f"Stopped after {MAX_FAQS_PER_IMPORT} rows.")
            break
        row = {k.strip().lower(): (v or "") for k, v in raw.items() if k}
        row["aliases"] = [a for a in (row.get("aliases") or "").split("|") if a.strip()]
        try:
            await create(ctx, tenant_id, row, actor, source="csv", translate_missing=translate_missing, bump=False)
            created += 1
        except Conflict:
            skipped += 1
        except ValidationFailed as exc:
            errors.append(f"Row {n}: {exc.message}")
    if created:
        await _bump(ctx, uuid.UUID(str(tenant_id)))
    return {"created": created, "skipped_duplicates": skipped, "errors": errors[:50]}
