"""Language detection (pure) and cheap Banglish → Bangla transliteration for retrieval.

Reply rules (brief, "Language"):
  Bangla script or Banglish → reply in Bangla.  English → reply in English.
  Mixed → the sentence's main language.  Very short follow-ups reuse the previous turn's language.
Decisions this module makes explicit:
  * A short follow-up written in Bangla script is always Bangla (script is a strong signal); a short Latin
    follow-up (≤ 3 words) reuses the previous reply language, because "fee?" or "kobe?" alone is ambiguous.
  * Codes ("AB-1"), numbers, URLs, emails and neutral technical words ("SSL", "DNS", "PDF") carry no language.
    A message with nothing else reuses the previous language, else the tenant default.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

from . import text as T

Detected = Literal["bn", "en", "banglish", "mixed_bn", "mixed_en", "none"]
Reply = Literal["bn", "en"]

_URL = re.compile(r"https?://\S+|www\.\S+|\S+@\S+\.\w+")

# Neutral words: technical terms used unchanged in both languages. They never decide the language.
NEUTRAL = frozenset("""
ok okay ssl tls dns api pdf csv xlsx doc docx otp sms email e-mail url http https www vps cpu ram gb mb tb kb ssd
id nid login logout password username wifi app apps admin dashboard server cloud online offline ip vpn bkash nagad
""".split())

# Frequent romanised-Bangla words. Hits here (and absence of English hits) mark a Latin sentence as Banglish.
BANGLISH = frozenset("""
ami amar amake amra amader apni apnar apnader apnake tumi tomar tomake tui tor se shey tar tader
ki kivabe kibhabe kibhaabe kemne keno kno kobe kokhon kothay kothai kotha koto kotoh koyta koiti koyti kon kono konta
ache achhe ase ashe asche nai nei na hobe hbe hoy hoi hoye hoyeche hoyse hocche hosse holo hole
kor kori korbo korbe korben korte korle kore korun koren korsi korchi korechi koreche korlam
dorkar lagbe lage laglo chai chaai chacchi chaichi jabe jabo jai jay jete pabo pabe pai pay pete dite dibo debo deya dewa diye
ar aar ebong kintu jodi tahole tahle tobe othoba ba ekta ekti ekhane okhane ekhon akhon tokhon porjonto
gulo guli theke jonno jnno niye shathe sathe moddhe upore niche pore age agey modhye
bhai vai apu bhaiya dhonnobad donnobad shuvo bhalo valo kemon accha acha thik
eta ota oita eita oi ei sei shei sob shob shobai bolo bolen bolun janan janaben jante janate janbo pari parbo parben
din mash bochor shomoy somoy taka tk poisa khoroch dam daam mullo ferot fert joma
""".split())

# Frequent English function and question words.
ENGLISH = frozenset("""
the a an is are was were be been am do does did can could will would should shall may might must
what how when where which who whom why whose
i me my mine you your yours we our us they them their it its this that these those there here
to of for in on at by with from about into over under after before between during without within
and or but if then so not no yes please thanks thank
much many more most less any some all each every other such only also just than too very
have has had get got make made need want know tell give take use set change cancel find show
""".split())

_STRONG_EN = frozenset("the is are what how when where which why does do can could would should my your".split())


@dataclass(frozen=True)
class Detection:
    detected: Detected
    reply: Reply
    reused_previous: bool = False
    bangla_letters: int = 0
    latin_letters: int = 0
    banglish_hits: int = 0
    english_hits: int = 0

    def as_debug(self) -> dict:
        return {"detected": self.detected, "reply": self.reply, "reused_previous": self.reused_previous}


def _latin_words(text: str) -> list[str]:
    out = []
    for w in T.words(text):
        if T.is_bangla_word(w) or not T.LATIN_LETTER.search(w):
            continue
        if w in NEUTRAL or T.CODE.fullmatch(w) or any(ch.isdigit() for ch in w):
            continue
        out.append(w)
    return out


def detect(message: str, *, previous_reply: Reply | None = None, default_reply: Reply = "bn") -> Detection:
    """Decide the detected language and the reply language for one user message."""
    stripped = _URL.sub(" ", T.nfc(message))
    bn_words = [w for w in T.words(stripped) if T.is_bangla_word(w)]
    lat_words = _latin_words(stripped)
    bn_letters = sum(len(T.BN_LETTER.findall(w)) for w in bn_words)
    lat_letters = sum(len(w) for w in lat_words)
    fallback: Reply = previous_reply or default_reply

    if not bn_words and not lat_words:
        return Detection("none", fallback, reused_previous=previous_reply is not None)

    bl_hits = sum(1 for w in lat_words if w in BANGLISH)
    en_hits = sum(1 for w in lat_words if w in ENGLISH)
    stats = {"bangla_letters": bn_letters, "latin_letters": lat_letters, "banglish_hits": bl_hits, "english_hits": en_hits}

    if bn_words and not lat_words:
        return Detection("bn", "bn", **stats)

    latin_kind: Literal["en", "banglish"]
    if bl_hits > en_hits:
        latin_kind = "banglish"
    elif en_hits > bl_hits:
        latin_kind = "en"
    else:
        # Tie (often zero hits: "Growth plan price?"). Strong English markers win, else English by default
        # unless the previous turn was Bangla, in which case romanised words are more likely Banglish.
        latin_kind = "en" if any(w in _STRONG_EN for w in lat_words) or previous_reply != "bn" else "banglish"

    if not bn_words:
        short = len(lat_words) <= 3
        if short and previous_reply is not None:
            return Detection(latin_kind, previous_reply, reused_previous=True, **stats)
        return Detection(latin_kind, "bn" if latin_kind == "banglish" else "en", **stats)

    # Both scripts present: the grammatical frame decides, not letter counts. Borrowed English nouns inside a
    # Bangla sentence ("আমার SSL certificate কবে expire হবে?") count half; function words count fully.
    other_latin = len(lat_words) - bl_hits - en_hits
    bn_weight = len(bn_words) + bl_hits + (0.5 * other_latin if latin_kind == "banglish" else 0)
    en_weight = en_hits + (0.5 * other_latin if latin_kind == "en" else 0)
    if bn_weight >= en_weight:
        return Detection("mixed_bn", "bn", **stats)
    return Detection("mixed_en", "en", **stats)


# ------------------------------------------------------------------------------------------- transliteration
# Common romanised words with their usual Bangla spelling. Checked before the phonetic rules, which cannot
# tell ত/ট, দ/ড, স/শ/ষ or ন/ণ apart. Tenants extend this with glossary variants (variants_roman).
COMMON_ROMAN = {
    "taka": "টাকা", "tk": "টাকা", "koto": "কত", "kobe": "কবে", "kivabe": "কীভাবে", "kibhabe": "কীভাবে",
    "kemne": "কীভাবে", "ki": "কী", "keno": "কেন", "kothay": "কোথায়", "kothai": "কোথায়", "kon": "কোন",
    "koyta": "কয়টা", "koyti": "কয়টি", "dam": "দাম", "daam": "দাম", "mullo": "মূল্য", "khoroch": "খরচ",
    "fee": "ফি", "fi": "ফি", "somoy": "সময়", "shomoy": "সময়", "din": "দিন", "mash": "মাস", "bochor": "বছর",
    "ferot": "ফেরত", "fert": "ফেরত", "bill": "বিল", "joma": "জমা", "dorkar": "দরকার", "lagbe": "লাগবে",
    "niyom": "নিয়ম", "shorto": "শর্ত", "sorto": "শর্ত", "nibondhon": "নিবন্ধন", "abedon": "আবেদন",
    "sheba": "সেবা", "seba": "সেবা", "sohayota": "সহায়তা", "jogajog": "যোগাযোগ", "thikana": "ঠিকানা",
    "phone": "ফোন", "number": "নম্বর", "nombor": "নম্বর", "porikolpona": "পরিকল্পনা", "pokkho": "পক্ষ",
    "batil": "বাতিল", "poriborton": "পরিবর্তন", "nobayon": "নবায়ন", "mead": "মেয়াদ",
    "meyad": "মেয়াদ", "ses": "শেষ", "shesh": "শেষ", "shuru": "শুরু", "suru": "শুরু", "jonno": "জন্য",
    "account": "অ্যাকাউন্ট", "password": "পাসওয়ার্ড", "backup": "ব্যাকআপ", "server": "সার্ভার",
    "domain": "ডোমেইন", "plan": "প্ল্যান", "payment": "পেমেন্ট", "refund": "রিফান্ড", "support": "সাপোর্ট",
}

_CONS = [  # longest first
    ("chh", "ছ"), ("kkh", "ক্ষ"), ("ksh", "ক্ষ"), ("ng", "ং"), ("kh", "খ"), ("gh", "ঘ"), ("ch", "চ"), ("jh", "ঝ"),
    ("th", "থ"), ("dh", "ধ"), ("ph", "ফ"), ("bh", "ভ"), ("sh", "শ"), ("rh", "ঢ়"),
    ("k", "ক"), ("g", "গ"), ("c", "চ"), ("j", "জ"), ("t", "ত"), ("d", "দ"), ("n", "ন"), ("p", "প"), ("f", "ফ"),
    ("b", "ব"), ("m", "ম"), ("r", "র"), ("l", "ল"), ("s", "স"), ("h", "হ"), ("z", "জ"), ("v", "ভ"), ("q", "ক"),
    ("x", "ক্স"), ("y", "য়"), ("w", "ও"),
]
_VOW_INDEP = [("oi", "ঐ"), ("ou", "ঔ"), ("ee", "ঈ"), ("oo", "উ"), ("a", "আ"), ("i", "ই"), ("u", "উ"), ("e", "এ"), ("o", "অ")]
_VOW_SIGN = [("oi", "ৈ"), ("ou", "ৌ"), ("ee", "ী"), ("oo", "ু"), ("a", "া"), ("i", "ি"), ("u", "ু"), ("e", "ে"), ("o", "")]
_HASANTA = "্"


def _match(word: str, i: int, table: list[tuple[str, str]]) -> tuple[str, str] | None:
    for rom, bn in table:
        if word.startswith(rom, i):
            return rom, bn
    return None


def transliterate_word(word: str) -> str:
    """Phonetic romanised → Bangla for one lowercase ASCII word. Approximate by design."""
    w = word.lower()
    if w in COMMON_ROMAN:
        return COMMON_ROMAN[w]
    if not w.isascii() or not w.isalpha():
        return word
    out: list[str] = []
    i, prev_cons = 0, False
    while i < len(w):
        c = _match(w, i, _CONS)
        if c:
            if prev_cons and c[1] not in ("ং",):
                out.append(_HASANTA)
            out.append(c[1])
            i += len(c[0])
            prev_cons = c[1] not in ("ং", "ও")
            continue
        table = _VOW_SIGN if prev_cons else _VOW_INDEP
        v = _match(w, i, table)
        if v:
            out.append(v[1])
            i += len(v[0])
        else:
            i += 1
        prev_cons = False
    return "".join(out).rstrip(_HASANTA)


def transliterate(text: str) -> str:
    """Transliterate the romanised words of a message; Bangla words, codes, numbers and neutral words stay."""
    parts = []
    for w in T.words(text):
        if T.is_bangla_word(w) or w in NEUTRAL or any(ch.isdigit() for ch in w):
            parts.append(w)
        else:
            parts.append(transliterate_word(w))
    return " ".join(parts)
