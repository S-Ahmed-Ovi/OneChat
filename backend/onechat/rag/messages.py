"""Localised fixed replies: fallbacks, greetings, errors. Tenants override any of them in settings
(``data.messages.<key>.<lang>``); placeholders {bot_name}, {company} and {topics} are filled safely."""
from __future__ import annotations

import string

DEFAULTS: dict[str, dict[str, str]] = {
    "out_of_scope": {
        "en": "Sorry, I can only answer questions about {company}{topics_en}. Could you ask about that?",
        "bn": "দুঃখিত, আমি শুধু {company} সম্পর্কিত প্রশ্নের উত্তর দিতে পারি{topics_bn}। সে বিষয়ে কিছু জানতে চাইলে জিজ্ঞেস করুন।",
    },
    "no_answer": {
        "en": "Sorry, I couldn't find that in {company}'s information. Please try rephrasing, or contact the {company} team.",
        "bn": "দুঃখিত, {company}-এর তথ্যে এ বিষয়ে কিছু পাইনি। প্রশ্নটি একটু অন্যভাবে লিখে দেখুন, অথবা {company} টিমের সাথে যোগাযোগ করুন।",
    },
    "greeting": {
        "en": "Hello! I'm {bot_name}. How can I help you with {company} today?",
        "bn": "হ্যালো! আমি {bot_name}। {company} নিয়ে আপনাকে কীভাবে সাহায্য করতে পারি?",
    },
    "thanks": {
        "en": "You're welcome! Anything else I can help with?",
        "bn": "আপনাকেও ধন্যবাদ! আর কিছু জানতে চান?",
    },
    "busy": {
        "en": "Sorry, I can't answer right now. Please try again in a moment.",
        "bn": "দুঃখিত, এই মুহূর্তে উত্তর দিতে পারছি না। একটু পরে আবার চেষ্টা করুন।",
    },
}

_THANKS = ("thank", "thanks", "thx", "ty", "dhonnobad", "donnobad", "ধন্যবাদ", "shukriya")


class _Safe(dict):
    def __missing__(self, key):
        return ""


def render(key: str, lang: str, *, settings: dict | None = None, bot_name: str = "", company: str = "") -> str:
    lang = "bn" if lang == "bn" else "en"
    override = (((settings or {}).get("messages") or {}).get(key) or {}).get(lang)
    template = override or DEFAULTS[key][lang]
    topics = ((settings or {}).get("topics") or {}).get(lang, "") or ""
    values = _Safe(bot_name=bot_name or company or "", company=company or "",
                   topics=topics, topics_en=f" ({topics})" if topics and lang == "en" else "",
                   topics_bn=f" ({topics})" if topics and lang == "bn" else "")
    try:
        text = string.Formatter().vformat(template, (), values)
    except (ValueError, IndexError, KeyError):
        text = DEFAULTS[key][lang].format_map(values)
    return text + _contact_line(key, lang, settings)


CONTACT = {"en": "You can also reach us at: {contact}", "bn": "আমাদের সাথে যোগাযোগ: {contact}"}


def _contact_line(key: str, lang: str, settings: dict | None) -> str:
    """The style option "say so and give a contact" adds the business's contact to the don't-know replies."""
    style = (settings or {}).get("style") or {}
    contact = " ".join(str(style.get("contact") or "").split())
    if key not in ("no_answer", "out_of_scope") or style.get("unknown") != "contact" or not contact:
        return ""
    return "\n" + CONTACT[lang].replace("{contact}", contact)


def smalltalk_key(text: str) -> str:
    low = text.lower()
    return "thanks" if any(t in low for t in _THANKS) else "greeting"
