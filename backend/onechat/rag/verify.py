"""Answer post-checks: sentinels, exact-value verification and citations (Phase 0, Appendix A.5)."""
from __future__ import annotations

import re
from dataclasses import dataclass

from . import text as T
from .prompting import NO_ANSWER, OUT_OF_DOMAIN
from .retrieve import Context

_CITE = re.compile(r"\[(S\d{1,2})\]")
_LIST_MARK = re.compile(r"(?m)^\s*\d{1,2}[.)]\s+")
SENTINEL_HOLD = max(len(NO_ANSWER), len(OUT_OF_DOMAIN))


def sentinel(text: str) -> str | None:
    """The sentinel the answer consists of, if any. Tolerates whitespace, quotes and a trailing full stop."""
    t = text.strip().strip("`'\"“”").rstrip(".।").strip()
    if t == NO_ANSWER:
        return NO_ANSWER
    if t == OUT_OF_DOMAIN:
        return OUT_OF_DOMAIN
    return None


def could_become_sentinel(prefix: str) -> bool:
    """While streaming: True while the text so far could still turn out to be a sentinel."""
    t = prefix.lstrip().lstrip("`'\"“")
    return any(s.startswith(t) for s in (NO_ANSWER, OUT_OF_DOMAIN)) if t else True


@dataclass(frozen=True)
class Verification:
    ok: bool
    unsupported: list[str]
    checked: list[str]


def verify_values(answer: str, contexts: list[Context]) -> Verification:
    """Every number in the answer must appear in the excerpts (digit-normalised, Bangla or ASCII digits).
    Citation ids and list numbering are not values."""
    body = _LIST_MARK.sub("", _CITE.sub("", answer))
    found = T.numbers(body)
    allowed: set[str] = set()
    for c in contexts:
        allowed.update(T.numbers(c.text))
    loose = {n.split(".")[0] for n in allowed}
    unsupported = [n for n in found if n not in allowed and not (n.endswith(".0") and n[:-2] in loose)]
    return Verification(not unsupported, unsupported, found)


def citations(answer: str, contexts: list[Context]) -> tuple[list[Context], str]:
    """Contexts actually cited, in order of first citation, and the answer with unknown citation ids removed."""
    by_id = {c.sid: c for c in contexts}
    cited: list[Context] = []
    for sid in _CITE.findall(answer):
        if sid in by_id and by_id[sid] not in cited:
            cited.append(by_id[sid])
    cleaned = _CITE.sub(lambda m: m.group(0) if m.group(1) in by_id else "", answer)
    return cited, re.sub(r"[ \t]+([.,।])", r"\1", cleaned)
