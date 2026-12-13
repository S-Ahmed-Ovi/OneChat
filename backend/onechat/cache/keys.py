"""Cache keys, the entity/number signature, and the "never cache this" checks. Pure functions.

Every key lives under the tenant prefix ``t:{<uuid>}:`` and embeds the version counters it depends on
(kb, cfg, epoch), so a change makes old entries unreachable at once; they then expire by TTL (no scan-and-delete).
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass

from ..core import redis_keys
from ..rag import text as T
from ..rag.query import QueryAnalysis

# Negation / exception markers change the meaning of otherwise-identical questions ("refund with" vs "without").
NEGATIONS = frozenset("""
not no without except excluding never non dont don't cannot can't isnt isn't
না নয় নয় নেই ছাড়া ছাড়া বাদে ব্যতীত বাদ
chara bade noy nai nei
""".split())

_EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
_PHONE = re.compile(r"(?:\+?88)?0?1[3-9]\d{8}\b|\+\d{8,15}\b")
_LONG_DIGITS = re.compile(r"\d{9,}")


@dataclass(frozen=True)
class Versions:
    kb: int
    cfg: int
    epoch: int

    @staticmethod
    def from_hash(h: dict) -> Versions:
        return Versions(int(h.get("kb", 1)), int(h.get("cfg", 1)), int(h.get("epoch", 1)))

    def tag(self) -> str:
        return f"{self.kb}.{self.cfg}.{self.epoch}"


def cache_text(text: str) -> str:
    """Normalised question text for exact matching: search form, punctuation dropped, single spaces."""
    return " ".join(T.words(text))


def _h(*parts: str, n: int = 32) -> str:
    return hashlib.sha256("\x1f".join(parts).encode()).hexdigest()[:n]


def signature(a: QueryAnalysis) -> str:
    """Sorted numbers, entity values, codes and negation markers of the (standalone) question, hashed. Questions
    with different signatures never share a semantic cache entry (filtered inside the store, not after)."""
    parts = set(a.numbers) | {v for _, v in a.entities} | set(a.codes)
    words = set(T.words(a.normalized))
    parts |= {f"neg:{w}" for w in words if w in NEGATIONS}
    if not parts:
        return "none"
    return _h(*sorted(parts), n=16)


def has_personal_data(text: str) -> bool:
    plain = T.to_ascii_digits(T.nfc(text))
    return bool(_EMAIL.search(plain) or _PHONE.search(plain.replace(" ", "").replace("-", "")) or _LONG_DIGITS.search(plain))


def length_ok(a_tokens: int, b_tokens: int) -> bool:
    if a_tokens == 0 or b_tokens == 0:
        return a_tokens == b_tokens
    r = a_tokens / b_tokens
    return 0.5 <= r <= 2.0


# ------------------------------------------------------------------------------------------- keys
def l1_key(tid, question: str, lang: str, v: Versions, model: str) -> str:
    return redis_keys.t(tid, "l1", _h(cache_text(question), lang, v.tag(), model))


def faq_exact_key(tid, question: str, v: Versions) -> str:
    return redis_keys.t(tid, "faqx", str(v.kb), str(v.epoch), _h(cache_text(question)))


def faq_ready_key(tid, v: Versions) -> str:
    return redis_keys.t(tid, "faqready", str(v.kb), str(v.epoch))


def l3_key(tid, a: QueryAnalysis, v: Versions, generation: int) -> str:
    return redis_keys.t(tid, "l3", _h(a.lexical, a.expanded, a.embed_text, a.intent, ",".join(sorted(a.codes)),
                                      ",".join(sorted(f"{n}:{x}" for n, x in a.entities)), v.tag(), str(generation)))


def l4_key(tid, model: str, text: str) -> str:
    return redis_keys.t(tid, "l4", _h(model, n=12), _h(T.clean(text)))


def flight_key(l1: str) -> str:
    return l1.replace(":l1:", ":sf:", 1)


def metrics_key(tid, day: str) -> str:
    return redis_keys.t(tid, "metrics", day)


def vec_index(tid, layer: str, dim: int, model: str) -> tuple[str, str]:
    """(index name, key prefix) for a tenant's semantic layer. Model and dimension are part of the name, so a model
    change starts a new index instead of mixing vectors."""
    m = _h(model, n=8)
    return redis_keys.t(tid, "idx", layer, f"{dim}", m), redis_keys.t(tid, layer, f"{dim}", m) + ":"
