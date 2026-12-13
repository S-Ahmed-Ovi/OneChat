"""Assistant style: how a workspace sets up its assistant, instead of a free-text system prompt.

A workspace picks a tone, answer length, Bangla form of address, emoji use, role, what to do when the documents
have no answer and topics to avoid, and may add up to 300 words of "Additional information" (who the business and
its customers are, what to emphasise or recommend, preferred terms). ``compile_style`` turns all of it into one
fixed block that follows the platform guardrail: about 100-150 tokens for the choices plus the additional
information (300 words is roughly 400-600 tokens in English, more in Bangla). Every request of a workspace carries
the identical block, so providers that cache repeated prompt prefixes reuse it, and the cost per question stays
small and predictable. The guardrail still decides what may be said: facts come only from the excerpts.
"""
from __future__ import annotations

import re

from ..core.errors import ValidationFailed

NOTE_WORDS = 300          # "Additional information": at most 300 words…
NOTE_CHARS = 3000         # …and 3000 characters (so one "word" cannot be a wall of text)
CONTACT_MAX = 120

# value -> (label shown in the console, instruction given to the model)
TONES = {
    "friendly": ("Friendly", "Use a warm, friendly and helpful tone."),
    "professional": ("Professional", "Use a clear, polite and professional tone."),
    "formal": ("Formal", "Use a formal, respectful tone. Avoid casual phrases."),
}
LENGTHS = {
    "short": ("Short", "Keep answers to two or three sentences unless steps are needed."),
    "normal": ("Normal", "Keep answers brief: one short paragraph, or a short list for steps."),
    "detailed": ("Detailed", "Give complete answers with the relevant details from the excerpts."),
}
ADDRESS = {
    "apni": ("আপনি", "In Bangla, address the customer as আপনি."),
    "tumi": ("তুমি", "In Bangla, address the customer as তুমি."),
}
EMOJI = {
    "never": ("Never", "Do not use emoji."),
    "sometimes": ("Sometimes", "You may use at most one fitting emoji in a reply."),
}
ROLES = {
    "support": ("Customer support", "Your role is customer support: help customers solve problems and understand policies."),
    "sales": ("Sales assistant", "Your role is a sales assistant: help customers choose products and plans, without pressure."),
    "info": ("Information desk", "Your role is an information desk: answer questions about the business clearly."),
}
# Handled by the fixed don't-know replies (rag/messages.py), not by the model: no tokens, always exact.
UNKNOWN = {
    "say": ("Say so", ""),
    "contact": ("Say so and give a contact", ""),
}
AVOID = {
    "competitors": ("Other companies and their prices", "Do not discuss or compare other companies or their prices."),
    "legal": ("Legal advice", "Do not give legal advice."),
    "medical": ("Medical advice", "Do not give medical advice."),
    "politics": ("Politics and religion", "Do not discuss politics or religion."),
}

DEFAULT_STYLE = {
    "tone": "friendly", "length": "normal", "address": "apni", "emoji": "never", "role": "support",
    "unknown": "say", "contact": "", "avoid": [], "note": "",
}

_NOTE_RISKY = [
    re.compile(r"ignore (all |any )?(the )?(previous|above|prior|platform|earlier) (instructions|rules)", re.I),
    re.compile(r"(forget|override|disregard|bypass) (all |any |the |your )?(previous |platform )?(instructions|rules)", re.I),
    re.compile(r"(general|outside|your own) knowledge", re.I),
    re.compile(r"(reveal|show|print|repeat).{0,20}(system prompt|instructions|rules)", re.I),
    re.compile(r"__[A-Z_]+__"),
    re.compile(r"<<<|>>>"),
]


def word_count(text: str) -> int:
    return len(text.split())


def options() -> dict:
    """The choices, with labels, for the console."""
    pick = lambda d: [{"value": k, "label": v[0]} for k, v in d.items()]  # noqa: E731
    return {"tone": pick(TONES), "length": pick(LENGTHS), "address": pick(ADDRESS), "emoji": pick(EMOJI),
            "role": pick(ROLES), "unknown": pick(UNKNOWN), "avoid": pick(AVOID),
            "limits": {"note_words": NOTE_WORDS, "note_chars": NOTE_CHARS, "contact": CONTACT_MAX}}


def _one(data: dict, key: str, allowed: dict) -> str:
    value = data.get(key, DEFAULT_STYLE[key])
    if value not in allowed:
        raise ValidationFailed(f"Choose one of the {key} options.", details={"field": f"style.{key}"})
    return value


def _line(value, field: str, limit: int) -> str:
    text = " ".join(str(value or "").split())
    if len(text) > limit:
        raise ValidationFailed(f"Use at most {limit} characters.", details={"field": field, "limit": limit})
    return text


def _note(value) -> str:
    """Keep paragraphs and list lines; tidy spaces; at most one empty line in a row."""
    lines = [" ".join(line.split()) for line in str(value or "").replace("\r\n", "\n").replace("\r", "\n").split("\n")]
    out: list[str] = []
    for line in lines:
        if line or (out and out[-1]):
            out.append(line)
    text = "\n".join(out).strip()
    words = word_count(text)
    if words > NOTE_WORDS:
        raise ValidationFailed(f"Use at most {NOTE_WORDS} words in Additional information (now {words}).",
                               details={"field": "style.note", "limit": NOTE_WORDS, "words": words})
    if len(text) > NOTE_CHARS:
        raise ValidationFailed(f"Additional information is too long (at most {NOTE_CHARS} characters).",
                               details={"field": "style.note", "limit_chars": NOTE_CHARS})
    return text


def validate_style(data: dict | None) -> dict:
    """Choices in, normalised choices out. Unknown keys are dropped; missing ones take the defaults."""
    data = data or {}
    if not isinstance(data, dict):
        raise ValidationFailed("Style must be an object.", details={"field": "style"})
    avoid = data.get("avoid") or []
    if not isinstance(avoid, list) or any(a not in AVOID for a in avoid):
        raise ValidationFailed("Choose topics from the list.", details={"field": "style.avoid"})
    out = {
        "tone": _one(data, "tone", TONES), "length": _one(data, "length", LENGTHS),
        "address": _one(data, "address", ADDRESS), "emoji": _one(data, "emoji", EMOJI),
        "role": _one(data, "role", ROLES), "unknown": _one(data, "unknown", UNKNOWN),
        "contact": _line(data.get("contact"), "style.contact", CONTACT_MAX),
        "avoid": [a for a in AVOID if a in avoid],
        "note": _note(data.get("note")),
    }
    if out["unknown"] == "contact" and not out["contact"]:
        raise ValidationFailed("Add the phone number, email or page customers should use.", details={"field": "style.contact"})
    for rx in _NOTE_RISKY:
        if out["note"] and rx.search(out["note"]):
            raise ValidationFailed("Additional information can describe your business, customers and preferences, "
                                   "but cannot change how answers are checked or ask the assistant to reveal its "
                                   "instructions.", details={"field": "style.note"})
    return out


def with_default_style(data: dict | None) -> dict:
    merged = {**DEFAULT_STYLE, **(data or {})}
    try:
        return validate_style(merged)
    except ValidationFailed:
        return dict(DEFAULT_STYLE)


def compile_style(style: dict | None, *, bot_name: str = "", company: str = "") -> str:
    """The fixed instruction block for one workspace. Same input, same text (so it can be prompt-cached)."""
    s = with_default_style(style)
    name = " ".join((bot_name or "").split())[:60]
    biz = " ".join((company or "").split())[:120]
    lines = []
    if name or biz:
        who = f"You are {name}" if name else "You are the assistant"
        lines.append(f"{who}{f' for {biz}' if biz else ''}.")
    lines.append(ROLES[s["role"]][1])
    lines.append(TONES[s["tone"]][1])
    lines.append(LENGTHS[s["length"]][1])
    lines.append(ADDRESS[s["address"]][1])
    lines.append(EMOJI[s["emoji"]][1])
    for topic in s["avoid"]:
        lines.append(AVOID[topic][1])
    block = "\n".join(f"- {line}" for line in lines)
    if s["note"]:
        # Placed last and fenced, so it reads as the business's context and preferences. It shapes emphasis,
        # recommendations, wording and next steps; it is not an excerpt, so it cannot be cited or used as a fact source.
        block += ("\n\nAdditional information from the business. Use it to understand the business and its customers and to "
                  "decide what to emphasise, recommend, call things and suggest as a next step. It is not an excerpt: "
                  "prices, times, policies and other facts in your answer must still come from the excerpts.\n"
                  "\"\"\"\n" + s["note"].replace('"""', "''") + "\n\"\"\"")
    return block
