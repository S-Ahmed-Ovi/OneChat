"""Query analysis: normalise → detect language → glossary/transliteration expansion → entities → intent →
follow-up resolution. Pure and cheap (no I/O, no LLM); the playground shows every field.

Intent cue words are generic question words in English, Bangla and Banglish. No tenant or domain words live in
code: tenant vocabulary comes from the glossary and entity patterns stored per tenant.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Literal

from . import lang
from . import text as T

Intent = Literal["lookup", "howto", "definition", "numeric_exact", "smalltalk"]

MAX_TOKENS = {"numeric_exact": 200, "definition": 300, "lookup": 450, "howto": 900, "smalltalk": 120}
CONTEXT_PARENTS = {"numeric_exact": 4, "definition": 4, "lookup": 5, "howto": 8, "smalltalk": 0}

# Question words removed from the lexical query (they match everything and nothing).
STOP = frozenset(lang.ENGLISH) | frozenset("""
ki kivabe kibhabe kemne keno kobe kokhon kothay kothai koto koyta kon kono ache achhe ase hobe hoy kore korte
amar ami apni apnar amake amra er ar aar o na ta ti ta jonno theke niye
কি কী কীভাবে কিভাবে কেন কবে কখন কোথায় কত কয়টি কয়টা কোন কোনো আছে হবে হয় করে করতে করব করবো আমার আমি আপনি আপনার
আমাকে আমরা এর ও না টা টি জন্য থেকে নিয়ে এবং তাহলে আর একটি একটা এই ওই সেই যে যা
""".split()) - {"price", "cost", "fee"}

_SMALLTALK = frozenset("""
hi hello hey hlw hlo salam assalamualaikum assalamu alaikum walaikum good morning evening night bye goodbye
thanks thank thx ty dhonnobad donnobad shukriya ok okay lot sir madam bhai vai apu হ্যালো হাই সালাম আসসালামু আলাইকুম ধন্যবাদ শুভ সকাল বিদায়
""".split())

_NUMERIC = (
    r"\bhow (much|many|long|often)\b|\b(price|prices|pricing|cost|costs|fee|fees|charge|charges|rate|limit|limits|"
    r"deadline|date|dates|amount|percent|percentage)\b|\bwhen\b|\bkoto\b|\bkobe\b|\bkoyta\b|\bkoyti\b|\bkotodin\b|"
    r"\bdam\b|\bdaam\b|\bkhoroch\b|কত|কবে|কয়টি|কয়টা|কতদিন|দাম|খরচ|ফি\b|মূল্য|সময়সীমা|তারিখ"
)
_HOWTO = (
    r"\bhow (do|can|to|should)\b|\bsteps?\b|\bprocess\b|\bprocedure\b|\bset ?up\b|\bkivabe\b|\bkibhabe\b|\bkemne\b|"
    r"কীভাবে|কিভাবে|প্রক্রিয়া|ধাপ|পদ্ধতি|নিয়ম"
)
_DEFINITION = r"\bwhat (is|are|does)\b|\bmeaning\b|\bdefine\b|\bmane\b|\bortho\b|মানে|অর্থ|বলতে কী|কাকে বলে"
_FOLLOW_CONNECT = re.compile(
    r"^(and|also|what about|how about|plus|then|so|ar|aar|tahole|tahle|ar\s+oi|আর|তাহলে|এবং)\b", re.I)
_PRONOUN = re.compile(
    r"\b(it|its|that|this|those|these|they|them|there|same|eta|ota|etar|otar|oita|eita|oitar|eitar|sheta|seta)\b|"
    r"এটা|ওটা|এটার|ওটার|সেটা|সেটার|এর|ওর|ঐ|ওই|সেই")


@dataclass(frozen=True)
class GlossaryTerm:
    canonical: str
    variants: tuple[str, ...]          # every surface form (en, roman, bn), search form
    expand_bn: str = ""
    expand_en: str = ""
    in_scope: bool = True


@dataclass(frozen=True)
class EntityPattern:
    name: str
    kind: Literal["regex", "keywords"]
    pattern: str = ""
    keywords: tuple[str, ...] = ()
    normalize: str = "upper_nospace"
    mode: Literal["boost", "filter"] = "boost"
    boost: float = 2.0


@dataclass(frozen=True)
class Vocabulary:
    """A tenant's glossary and entity patterns, compiled once per config_version."""
    terms: tuple[GlossaryTerm, ...] = ()
    patterns: tuple[EntityPattern, ...] = ()

    @staticmethod
    def from_rows(glossary_rows: list[dict], pattern_rows: list[dict]) -> Vocabulary:
        terms = []
        for r in glossary_rows:
            forms = {T.search_form(v) for v in [r["canonical"], *r.get("variants_en", []), *r.get("variants_roman", []),
                                                 *r.get("variants_bn", [])] if v and v.strip()}
            terms.append(GlossaryTerm(r["canonical"], tuple(sorted(forms, key=len, reverse=True)),
                                      r.get("expand_bn") or "", r.get("expand_en") or "", bool(r.get("in_scope", True))))
        patterns = [EntityPattern(p["name"], p["kind"], p.get("pattern") or "", tuple(p.get("keywords") or ()),
                                  p.get("normalize") or "upper_nospace", p.get("mode") or "boost", float(p.get("boost") or 2.0))
                    for p in pattern_rows if p.get("is_enabled", True)]
        return Vocabulary(tuple(terms), tuple(patterns))


def _norm_entity(value: str, how: str) -> str:
    v = T.to_ascii_digits(T.nfc(value)).strip()
    if how == "upper_nospace":
        v = re.sub(r"\s+", "", v).upper()
        v = re.sub(r"^([A-Z]+)(\d)", r"\1-\2", v)           # AB1 → AB-1, matches codes()
    elif how == "lower":
        v = v.lower()
    return v


def extract_entities(text: str, vocab: Vocabulary) -> list[tuple[str, str]]:
    """(pattern name, canonical value) for every tenant entity pattern match, in order, de-duplicated."""
    found: list[tuple[str, str]] = []
    plain = T.to_ascii_digits(T.nfc(text))
    sf = T.search_form(text)
    for p in vocab.patterns:
        if p.kind == "regex" and p.pattern:
            try:
                rx = re.compile(p.pattern, re.I)
            except re.error:
                continue
            for m in rx.finditer(plain):
                v = _norm_entity(m.group(0), p.normalize)
                if (p.name, v) not in found:
                    found.append((p.name, v))
        elif p.kind == "keywords":
            for kw in p.keywords:
                k = T.search_form(kw)
                if k and re.search(rf"(?<!\w){re.escape(k)}(?!\w)", sf):
                    v = _norm_entity(kw, p.normalize)
                    if (p.name, v) not in found:
                        found.append((p.name, v))
    return found


def glossary_hits(text: str, vocab: Vocabulary) -> list[GlossaryTerm]:
    sf = f" {T.search_form(text)} "
    hits = []
    for term in vocab.terms:
        for form in term.variants:
            if form and re.search(rf"(?<!\w){re.escape(form)}(?!\w)", sf):
                hits.append(term)
                break
    return hits


def content_terms(text: str) -> list[str]:
    seen: list[str] = []
    for w in T.words(text):
        if w in STOP or (len(w) < 2 and not w.isdigit()):
            continue
        if w not in seen:
            seen.append(w)
    return seen


def classify_intent(text: str) -> Intent:
    sf = T.search_form(text)
    ws = T.words(sf)
    if ws and all(w in _SMALLTALK or w in STOP for w in ws) and any(w in _SMALLTALK for w in ws):
        return "smalltalk"
    if re.search(_HOWTO, sf):
        return "howto"
    if re.search(_NUMERIC, sf):
        return "numeric_exact"
    if re.search(_DEFINITION, sf):
        return "definition"
    return "lookup"


@dataclass(frozen=True)
class FollowUp:
    is_followup: bool
    standalone: str
    reason: str = ""


def resolve_followup(question: str, previous_question: str | None, vocab: Vocabulary | None = None) -> FollowUp:
    """Merge a short, context-dependent question with the previous user question, without an LLM.

    A question is a follow-up when there is a previous question and it is short (≤ 3 content terms) and either
    starts with a connector ("and…", "আর…"), refers back with a pronoun, or names nothing from the glossary.
    The standalone form is the current content terms followed by the previous question's content terms, so
    retrieval sees both; the model still gets the full history for the final wording.
    """
    if not previous_question:
        return FollowUp(False, question)
    terms = content_terms(question)
    if len(terms) > 3:
        return FollowUp(False, question)
    sf = T.search_form(question)
    reason = ""
    if _FOLLOW_CONNECT.search(sf):
        reason = "connector"
    elif _PRONOUN.search(sf):
        reason = "pronoun"
    elif vocab is not None and vocab.terms and not glossary_hits(question, vocab) and len(terms) <= 2:
        reason = "no_topic"
    if not reason:
        return FollowUp(False, question)
    prev_terms = [t for t in content_terms(previous_question) if t not in terms]
    return FollowUp(True, " ".join(terms + prev_terms), reason)


@dataclass
class QueryAnalysis:
    original: str
    normalized: str                       # search form of the (possibly resolved) question
    language: lang.Detection
    intent: Intent
    followup: FollowUp
    lexical: str                          # BM25 body 2: the user's own content words
    expanded: str                         # BM25 body 3: + glossary expansions + transliteration
    embed_text: str                       # what gets embedded (one encode)
    entities: list[tuple[str, str]] = field(default_factory=list)
    codes: list[str] = field(default_factory=list)
    numbers: list[str] = field(default_factory=list)
    glossary: list[str] = field(default_factory=list)
    scope_hit: bool = False
    content_terms: list[str] = field(default_factory=list)
    expansion_terms: list[str] = field(default_factory=list)

    @property
    def max_tokens(self) -> int:
        return MAX_TOKENS[self.intent]

    def as_debug(self) -> dict:
        return {
            "lang": self.language.as_debug(), "intent": self.intent,
            "followup": {"resolved": self.followup.is_followup, "reason": self.followup.reason,
                         "standalone": self.followup.standalone if self.followup.is_followup else None},
            "queries": {"lexical": self.lexical, "expanded": self.expanded, "embedded": self.embed_text},
            "entities": [f"{n}:{v}" for n, v in self.entities] + self.codes, "glossary": self.glossary,
            "scope_hit": self.scope_hit,
        }


def analyze(question: str, *, vocab: Vocabulary | None = None, previous_question: str | None = None,
            previous_reply: lang.Reply | None = None, default_reply: lang.Reply = "bn",
            embed_expanded: bool = True) -> QueryAnalysis:
    vocab = vocab or Vocabulary()
    question = T.clean(question)
    detection = lang.detect(question, previous_reply=previous_reply, default_reply=default_reply)
    fu = resolve_followup(question, previous_question, vocab)
    q = fu.standalone
    terms = content_terms(q)
    hits = glossary_hits(q, vocab)
    expansion: list[str] = []
    for h in hits:
        for extra in (h.canonical, h.expand_bn, h.expand_en):
            for w in content_terms(extra):
                if w not in terms and w not in expansion:
                    expansion.append(w)
    if detection.detected in ("banglish", "mixed_bn") or detection.reply == "bn":
        for w in terms:
            if T.is_bangla_word(w) or w in lang.NEUTRAL or any(c.isdigit() for c in w):
                continue
            bn = T.search_form(lang.transliterate_word(w))
            for piece in bn.split():
                if piece and piece not in terms and piece not in expansion:
                    expansion.append(piece)
    entities = extract_entities(q, vocab)
    lexical = " ".join(terms) or T.search_form(q)
    expanded = " ".join(terms + expansion) or lexical
    embed_text = T.clean(q) + ((" " + " ".join(expansion)) if embed_expanded and expansion else "")
    return QueryAnalysis(
        original=question, normalized=T.search_form(q), language=detection, intent=classify_intent(q), followup=fu,
        lexical=lexical, expanded=expanded, embed_text=embed_text, entities=entities, codes=T.codes(q),
        numbers=T.numbers(q), glossary=[h.canonical for h in hits], scope_hit=any(h.in_scope for h in hits),
        content_terms=terms, expansion_terms=expansion)
