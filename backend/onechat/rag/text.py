"""Text normalisation shared by ingestion and query time. Pure functions only."""
from __future__ import annotations

import hashlib
import re
import unicodedata

BN_DIGITS = "০১২৩৪৫৬৭৮৯"
_TO_ASCII = str.maketrans(BN_DIGITS, "0123456789")
_TO_BN = str.maketrans("0123456789", BN_DIGITS)
# Zero-width characters. ZWJ/ZWNJ affect Bangla rendering, so they are removed only in the search form,
# never in text shown to people. The index strips them too (char filter zwj_strip), so both sides agree.
_ZW = re.compile("[​‌‍⁠﻿]")
_SPACE = re.compile(r"[ \t  -   　]+")

BN_LETTER = re.compile("[ঀ-৿]")
LATIN_LETTER = re.compile("[A-Za-z]")
# A word is a run of Bangla letters/marks, Latin letters, or digits (ASCII or Bangla), allowing inner
# apostrophes, dots in numbers and hyphens inside codes ("AB-1", "v2.1", "24/7" stays two tokens).
WORD = re.compile(r"[ঀ-৿]+|[A-Za-z0-9০-৯]+(?:[.\-'][A-Za-z0-9০-৯]+)*")
# Short alphanumeric codes such as "AB-1", "SKU 42", "A-12.3": letters then digits, optional hyphen.
CODE = re.compile(r"\b([A-Za-z]{1,6})[-\s]?(\d{1,4}(?:\.\d{1,3})?)\b")
NUMBER = re.compile(r"(?<![\w.])\d[\d,]*(?:\.\d+)?(?![\w])")


def nfc(text: str) -> str:
    return unicodedata.normalize("NFC", text)


def clean(text: str) -> str:
    """Display-safe cleanup: NFC, unify whitespace, trim. Keeps ZWJ/ZWNJ and Bangla digits."""
    text = nfc(text).replace("\r\n", "\n").replace("\r", "\n")
    return "\n".join(_SPACE.sub(" ", line).strip() for line in text.split("\n")).strip()


def search_form(text: str) -> str:
    """The form used for matching: NFC, zero-width removed, Bangla digits to ASCII, lowercase, single spaces."""
    text = _ZW.sub("", nfc(text)).translate(_TO_ASCII).lower()
    return _SPACE.sub(" ", text.replace("\n", " ")).strip()


def to_ascii_digits(text: str) -> str:
    return text.translate(_TO_ASCII)


def to_bn_digits(text: str) -> str:
    return text.translate(_TO_BN)


def words(text: str) -> list[str]:
    """Word tokens of the search form."""
    return WORD.findall(search_form(text))


def count_scripts(text: str) -> tuple[int, int]:
    """(Bangla letters, Latin letters)."""
    return len(BN_LETTER.findall(text)), len(LATIN_LETTER.findall(text))


def is_bangla_word(word: str) -> bool:
    return bool(BN_LETTER.search(word))


def numbers(text: str) -> list[str]:
    """Numbers in canonical form: ASCII digits, thousands separators removed, trailing '.0' kept as written."""
    out = []
    for m in NUMBER.finditer(to_ascii_digits(nfc(text))):
        out.append(m.group(0).replace(",", ""))
    return out


def canonical_code(prefix: str, number: str) -> str:
    return f"{prefix.upper()}-{number}"


def codes(text: str) -> list[str]:
    """Generic alphanumeric codes ("ab 1", "AB-1" → "AB-1"). Tenant entity patterns refine this per tenant."""
    seen: list[str] = []
    for m in CODE.finditer(to_ascii_digits(nfc(text))):
        prefix, sep = m.group(1), m.group(0)[len(m.group(1))]
        # "in 2024" is not a code; "AB 1" is. A space separator needs an all-caps prefix of 2+ letters.
        if sep.isspace() and not (prefix.isupper() and len(prefix) >= 2):
            continue
        c = canonical_code(prefix, m.group(2))
        if c not in seen:
            seen.append(c)
    return seen


def content_hash(text: str) -> str:
    return hashlib.sha256(search_form(text).encode()).hexdigest()
