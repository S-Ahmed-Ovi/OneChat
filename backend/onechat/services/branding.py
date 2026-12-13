"""Workspace settings shown in the widget (name, colour, texts, position) and the logo/avatar upload.

Settings are versioned: every save writes a new active row, so a bad change can be rolled back by saving an
older version again. Keys that change answers (bot name, topics, default language, cache overrides) bump the
workspace config version, which retires cached answers; purely visual keys do not.

Brand colour: any #RRGGBB is accepted. Text on the brand colour is white when white reaches 4.5:1 against it,
otherwise near-black or black (WCAG AA for normal text), so a light brand colour never produces unreadable buttons.
"""
from __future__ import annotations

import copy
import io
import json
import re
import uuid
from pathlib import Path
from typing import TYPE_CHECKING

from ..core.errors import Conflict, ValidationFailed
from ..db import queries_rag as R
from ..db import queries_widget as W
from ..db.jsonutil import jdump, jload
from ..rag.style import validate_style, with_default_style

if TYPE_CHECKING:
    from .audit import Actor

LANGS = ("bn", "en")
DARK_TEXT = "#16121A"
LIGHT_TEXT = "#FFFFFF"
ANSWER_KEYS = ("bot_name", "topics", "default_language", "cache", "style")
_HEX = re.compile(r"^#[0-9a-fA-F]{6}$")

DEFAULT_UI = {
    "en": {"placeholder": "Type your question…", "send": "Send", "open": "Open chat", "close": "Close chat",
           "sources": "Sources", "helpful": "Helpful", "not_helpful": "Not helpful", "thanks": "Thanks for the feedback.",
           "error": "Something went wrong. Try again.", "busy": "Many people are asking right now. Try again in a minute.",
           "over_quota": "This assistant has reached its monthly limit. Please contact us directly.",
           "rate_limited": "You're sending messages quickly. Wait a few seconds and try again.",
           "powered_by": "Powered by OneChat", "new_chat": "New chat", "language": "Language",
           "subtitle": "Usually answers in seconds", "searching": "Searching…", "stop": "Stop", "copy": "Copy",
           "copied": "Copied"},
    "bn": {"placeholder": "আপনার প্রশ্ন লিখুন…", "send": "পাঠান", "open": "চ্যাট খুলুন", "close": "চ্যাট বন্ধ করুন",
           "sources": "সূত্র", "helpful": "উপকারী", "not_helpful": "উপকারী নয়", "thanks": "মতামতের জন্য ধন্যবাদ।",
           "error": "কিছু একটা সমস্যা হয়েছে। আবার চেষ্টা করুন।",
           "busy": "এই মুহূর্তে অনেকে প্রশ্ন করছেন। এক মিনিট পরে আবার চেষ্টা করুন।",
           "over_quota": "এই সহকারী এ মাসের সীমায় পৌঁছেছে। অনুগ্রহ করে সরাসরি আমাদের সাথে যোগাযোগ করুন।",
           "rate_limited": "আপনি খুব দ্রুত বার্তা পাঠাচ্ছেন। কয়েক সেকেন্ড অপেক্ষা করে আবার চেষ্টা করুন।",
           "powered_by": "OneChat দ্বারা চালিত", "new_chat": "নতুন চ্যাট", "language": "ভাষা",
           "subtitle": "সাধারণত কয়েক সেকেন্ডে উত্তর দেয়", "searching": "খুঁজছি…", "stop": "থামান", "copy": "কপি করুন",
           "copied": "কপি হয়েছে"},
}


# ------------------------------------------------------------------------------------------- colour
def _channel(c: float) -> float:
    c /= 255
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def luminance(hex_color: str) -> float:
    h = hex_color.lstrip("#")
    r, g, b = (int(h[i:i + 2], 16) for i in (0, 2, 4))
    return 0.2126 * _channel(r) + 0.7152 * _channel(g) + 0.0722 * _channel(b)


def contrast(a: str, b: str) -> float:
    la, lb = sorted((luminance(a), luminance(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def brand_palette(color: str) -> dict:
    """Text colour on the brand colour, the ratios, and whether the brand colour itself can be used as text on white."""
    on_white = contrast(color, "#FFFFFF")
    # White first (brand look), then the near-black ink, then pure black: whenever white fails, black reaches
    # at least 4.58:1, so some choice always passes.
    text = next(c for c in (LIGHT_TEXT, DARK_TEXT, "#000000") if c == "#000000" or contrast(color, c) >= 4.5)
    return {"brand": color.upper(), "on_brand": text, "on_brand_contrast": round(contrast(color, text), 2),
            "brand_on_white_contrast": round(on_white, 2), "brand_as_text_ok": on_white >= 4.5}


# ------------------------------------------------------------------------------------------- validation
def _text(value, field: str, limit: int, *, required: bool = False) -> str:
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise ValidationFailed(f"{field} must be text.", details={"field": field})
    value = value.strip()
    if "<" in value and re.search(r"<\s*/?\s*[a-zA-Z]", value):
        raise ValidationFailed("HTML is not allowed here; use plain text.", details={"field": field})
    if len(value) > limit:
        raise ValidationFailed(f"Keep this under {limit} characters.", details={"field": field, "limit": limit})
    if required and not value:
        raise ValidationFailed("This field is required.", details={"field": field})
    return value


def _per_lang(value, field: str, limit: int) -> dict:
    value = value or {}
    if not isinstance(value, dict):
        raise ValidationFailed(f"{field} needs a Bangla and an English text.", details={"field": field})
    return {lang: _text(value.get(lang), f"{field}.{lang}", limit) for lang in LANGS}


def _asset_url(value, field: str, public_base: str) -> str | None:
    if not value:
        return None
    if not isinstance(value, str) or not value.startswith(public_base.rstrip("/") + "/assets/"):
        raise ValidationFailed("Upload the image here instead of linking to it.", details={"field": field})
    return value[:300]


def validate_settings(data: dict, *, public_base: str) -> dict:
    """Full settings document in, normalised document out. Unknown keys are dropped."""
    if not isinstance(data, dict):
        raise ValidationFailed("Settings must be an object.")
    color = (data.get("brand_color") or "#A8156A").strip()
    if not _HEX.match(color):
        raise ValidationFailed("Use a colour such as #A8156A.", details={"field": "brand_color"})
    widget = data.get("widget") or {}
    position = widget.get("position") or "bottom-right"
    if position not in ("bottom-right", "bottom-left"):
        raise ValidationFailed("Position must be bottom-right or bottom-left.", details={"field": "widget.position"})
    default_language = data.get("default_language") or "bn"
    if default_language not in LANGS:
        raise ValidationFailed("Default language must be bn or en.", details={"field": "default_language"})
    suggestions: dict = {}
    for lang in LANGS:
        items = (data.get("suggestions") or {}).get(lang) or []
        if not isinstance(items, list) or len(items) > 4:
            raise ValidationFailed("Add at most 4 suggested questions per language.", details={"field": f"suggestions.{lang}"})
        suggestions[lang] = [s for s in (_text(i, f"suggestions.{lang}", 80) for i in items) if s]
    cache = data.get("cache") or {}
    cache_out: dict = {"enabled": cache.get("enabled", True) is not False}
    for key in ("tau_faq", "tau_l2"):
        if cache.get(key) not in (None, ""):
            try:
                tau = float(cache[key])
            except (TypeError, ValueError):
                raise ValidationFailed("Thresholds are numbers between 0.80 and 0.99.", details={"field": f"cache.{key}"}) from None
            if not 0.80 <= tau <= 0.99:
                raise ValidationFailed("Thresholds are numbers between 0.80 and 0.99.", details={"field": f"cache.{key}"})
            cache_out[key] = round(tau, 3)
    return {
        "bot_name": _text(data.get("bot_name"), "bot_name", 60, required=True),
        "brand_color": color.upper(),
        "default_language": default_language,
        "languages": list(LANGS),
        "welcome": _per_lang(data.get("welcome"), "welcome", 300),
        "suggestions": suggestions,
        "topics": _per_lang(data.get("topics"), "topics", 500),
        "widget": {
            "position": position,
            "show_powered_by": widget.get("show_powered_by", True) is not False,
            "logo_url": _asset_url(widget.get("logo_url"), "widget.logo_url", public_base),
            "avatar_url": _asset_url(widget.get("avatar_url"), "widget.avatar_url", public_base),
        },
        "cache": cache_out,
        "style": validate_style(data.get("style")),
    }


def answers_changed(old: dict, new: dict) -> bool:
    return any((old or {}).get(k) != new.get(k) for k in ANSWER_KEYS)


def with_defaults(data: dict | None, company: str = "") -> dict:
    """Older rows (Phase 1 defaults) lack some keys; fill them so every reader sees the full shape."""
    d = copy.deepcopy(data or {})
    d.setdefault("bot_name", f"{company} Assistant".strip()[:60] or "Assistant")
    d.setdefault("brand_color", "#A8156A")
    d.setdefault("default_language", "bn")
    d.setdefault("welcome", {})
    d.setdefault("suggestions", {})
    d.setdefault("topics", {})
    for k in ("welcome", "topics"):
        if not isinstance(d[k], dict):
            d[k] = {}
        for lang in LANGS:
            d[k].setdefault(lang, "")
    for lang in LANGS:
        d["suggestions"].setdefault(lang, [])
    w = d.setdefault("widget", {})
    w.setdefault("position", "bottom-right")
    w.setdefault("show_powered_by", True)
    w.setdefault("logo_url", None)
    w.setdefault("avatar_url", None)
    d.setdefault("cache", {"enabled": True})
    d["style"] = with_default_style(d.get("style"))
    d["languages"] = list(LANGS)
    return d


# ------------------------------------------------------------------------------------------- service
async def get_settings(ctx, tenant_id) -> dict:
    async with ctx.db.tenant(tenant_id) as tx:
        row = await tx.one(R.SETTINGS_ACTIVE_APP)
        history = await tx.all(W.SETTINGS_HISTORY_APP)
        tenant = await tx.one(R.RAG_TENANT_APP)
    data = with_defaults(jload(row["data"]) if row else {}, tenant["name"] if tenant else "")
    return {"version": row["version"] if row else 0, "data": data, "palette": brand_palette(data["brand_color"]),
            "ui": DEFAULT_UI,
            "history": [{"version": h["version"], "is_active": h["is_active"],
                         "created_by": str(h["created_by"]) if h["created_by"] else None, "created_at": h["created_at"]}
                        for h in history]}


async def save_settings(ctx, tenant_id, data: dict, *, expected_version: int | None, actor: Actor) -> dict:
    clean = validate_settings(data, public_base=ctx.settings.public_base_url)
    tid = uuid.UUID(str(tenant_id))
    from .knowledge import _bump_config
    async with ctx.db.tenant(tid) as tx:
        current = await tx.one(R.SETTINGS_ACTIVE_APP)
        if expected_version is not None and current and current["version"] != expected_version:
            raise Conflict("Someone else saved these settings. Reload to see their changes.",
                           code="settings_changed", details={"current_version": current["version"]})
        old = jload(current["data"]) if current else {}
        version = await tx.scalar(W.SETTINGS_NEXT_APP)
        await tx.run(W.SETTINGS_DEACTIVATE_APP)
        await tx.one(W.SETTINGS_INSERT_ACTIVE_APP, version=version, data=jdump(clean),
                     created_by=uuid.UUID(actor.user_id) if actor.user_id else None)
        bumped = await _bump_config(tx) if answers_changed(old, clean) else None
        from . import audit
        await audit.tenant_event(tx, actor, "settings.saved", target_type="settings", target_id=str(version),
                                 after={"answers_changed": bumped is not None})
    if bumped:
        from .tenants import sync_versions
        await sync_versions(ctx, tid, bumped["kb_version"], bumped["config_version"], bumped["cache_epoch"])
    await ctx.redis.delete(_config_cache_key(tid))
    return await get_settings(ctx, tid)


def _config_cache_key(tid) -> str:
    from ..core import redis_keys
    return redis_keys.t(tid, "widget", "config")


# ------------------------------------------------------------------------------------------- images
IMAGE_KINDS = {"logo": 256, "avatar": 128}
MAX_IMAGE_BYTES = 512 * 1024


def reencode_image(raw: bytes, kind: str) -> bytes:
    """Decode with Pillow and write a fresh PNG (drops metadata, scripts in SVG-like payloads, odd chunks)."""
    if kind not in IMAGE_KINDS:
        raise ValidationFailed("Unknown image kind.", details={"field": "kind"})
    if len(raw) > MAX_IMAGE_BYTES:
        raise ValidationFailed("Images must be 512 KB or smaller.", details={"field": "file", "limit": MAX_IMAGE_BYTES})
    from PIL import Image, UnidentifiedImageError
    Image.MAX_IMAGE_PIXELS = 16_000_000
    try:
        img = Image.open(io.BytesIO(raw))
        if img.format not in ("PNG", "JPEG", "WEBP"):
            raise ValidationFailed("Upload a PNG, JPG or WebP image.", details={"field": "file"})
        img.load()
    except UnidentifiedImageError:
        raise ValidationFailed("Upload a PNG, JPG or WebP image.", details={"field": "file"}) from None
    except Image.DecompressionBombError:
        raise ValidationFailed("The image is too large.", details={"field": "file"}) from None
    img = img.convert("RGBA")
    side = IMAGE_KINDS[kind]
    img.thumbnail((side * 2, side * 2))       # 2x for sharp rendering on high-density screens
    out = io.BytesIO()
    img.save(out, format="PNG", optimize=True)
    return out.getvalue()


async def upload_image(ctx, tenant_id, kind: str, raw: bytes, *, actor: Actor) -> dict:
    png = reencode_image(raw, kind)
    import hashlib
    digest = hashlib.sha256(png).hexdigest()[:16]
    tid = uuid.UUID(str(tenant_id))
    rel = Path("brand") / tid.hex / f"{kind}-{digest}.png"
    target = Path(ctx.settings.public_assets_root) / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(".tmp")
    tmp.write_bytes(png)
    tmp.replace(target)
    url = f"{ctx.settings.public_base_url.rstrip('/')}/assets/{rel.as_posix()}"
    from . import audit
    async with ctx.db.tenant(tid) as tx:
        await audit.tenant_event(tx, actor, f"settings.{kind}_uploaded", target_type="asset", target_id=rel.as_posix())
    return {"url": url, "bytes": len(png), "kind": kind}


def embed_snippet(base_url: str, public_key: str) -> str:
    base = base_url.rstrip("/")
    return (f'<script src="{base}/widget/onechat.js" data-key="{public_key}" defer></script>')


def snippet_payload(base_url: str, public_key: str) -> dict:
    base = base_url.rstrip("/")
    return {"html": embed_snippet(base, public_key),
            "javascript": ("window.OneChat && window.OneChat.open();  // open the chat from your own button\n"
                           "window.OneChat && window.OneChat.setLanguage('en');"),
            "script_url": f"{base}/widget/onechat.js", "public_key": public_key,
            "config_json": json.dumps({"key": public_key, "api": base}, ensure_ascii=False)}
