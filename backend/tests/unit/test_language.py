"""Language detection table (brief: Bangla, English, Banglish, mixed, short follow-up, codes, numbers-only)."""
from __future__ import annotations

import pytest

from onechat.rag import lang
from onechat.rag import text as T

# (message, previous reply language, expected detected, expected reply)
TABLE = [
    # Bangla script
    ("গ্রোথ প্ল্যানের দাম কত?", None, "bn", "bn"),
    ("রিফান্ড পেতে কতদিন লাগে?", "en", "bn", "bn"),
    ("কবে?", "en", "bn", "bn"),                                  # short Bangla script stays Bangla
    # English
    ("What is the price of the Growth plan?", None, "en", "en"),
    ("How do I reset my password?", "bn", "en", "en"),
    ("Do you offer refunds on annual plans?", None, "en", "en"),
    # Banglish
    ("Growth plan er dam koto?", None, "banglish", "bn"),
    ("amar account kivabe bondho korbo", None, "banglish", "bn"),
    ("refund pete koto din lagbe?", None, "banglish", "bn"),
    ("kobe?", None, "banglish", "bn"),
    # Mixed: the grammatical frame decides
    ("আমার SSL certificate কবে expire হবে?", None, "mixed_bn", "bn"),
    ("How do I renew my SSL সার্টিফিকেট?", None, "mixed_en", "en"),
    ("backup নেওয়ার নিয়ম কী?", None, "mixed_bn", "bn"),
    # Short follow-ups reuse the previous reply language
    ("and the fee?", "bn", "en", "bn"),
    ("and the fee?", "en", "en", "en"),
    ("kobe?", "en", "banglish", "en"),
    ("Starter?", "bn", "banglish", "bn"),           # unknown word after a Bangla turn
    ("Starter?", "en", "en", "en"),
    # Codes, numbers, URLs only: previous language, else the tenant default
    ("AB-1", "en", "none", "en"),
    ("AB-1", None, "none", "bn"),
    ("12500", None, "none", "bn"),
    ("৪৫০০", "en", "none", "en"),
    ("https://example.com/pricing", "en", "none", "en"),
    ("SSL DNS", "en", "none", "en"),
]


@pytest.mark.parametrize("message,previous,detected,reply", TABLE)
def test_detection_table(message, previous, detected, reply):
    d = lang.detect(message, previous_reply=previous)
    assert (d.detected, d.reply) == (detected, reply), d


def test_default_reply_is_used_only_without_history():
    assert lang.detect("12500", default_reply="en").reply == "en"
    assert lang.detect("12500", previous_reply="bn", default_reply="en").reply == "bn"


def test_detection_is_deterministic_and_handles_odd_input():
    assert lang.detect("").detected == "none"
    assert lang.detect("   \n ").detected == "none"
    assert lang.detect("???").detected == "none"
    long = "What is the plan? " * 500
    assert lang.detect(long).reply == "en"
    # zero-width joiners and NFD input do not change the result
    assert lang.detect("র‍্যাম কত?").reply == "bn"


@pytest.mark.parametrize("roman,bangla", [
    ("koto", "কত"), ("kobe", "কবে"), ("taka", "টাকা"), ("kivabe", "কীভাবে"), ("ferot", "ফেরত"),
    ("prostab", "প্রস্তাব"), ("bondho", "বন্ধ"), ("amar", "আমার"), ("prokolpo", "প্রকল্প"), ("bikash", "বিকাশ"),
])
def test_transliteration(roman, bangla):
    # Rule-based phonetics cannot know where Bangla keeps the inherent vowel ("korbo" → কর্ব, as Avro does);
    # frequent words come from COMMON_ROMAN and tenant glossaries, so retrieval does not depend on the rules.
    assert lang.transliterate_word(roman) == bangla


def test_transliterate_keeps_bangla_codes_and_numbers():
    assert lang.transliterate("AB-1 er fee 500 taka?") == "ab-1 এর ফি 500 টাকা"


@pytest.mark.parametrize("raw,expected", [
    ("৳১২,৫০০", ["12500"]), ("from 3 to 14 days", ["3", "14"]), ("v2.1", []), ("price: 1,200.50", ["1200.50"]),
])
def test_numbers(raw, expected):
    assert T.numbers(raw) == expected


@pytest.mark.parametrize("raw,expected", [
    ("ab 1 and AB-8", ["AB-8"]), ("AB 1", ["AB-1"]), ("ab1", ["AB-1"]), ("in 2024", []), ("SKU-42", ["SKU-42"]),
])
def test_codes(raw, expected):
    assert T.codes(raw) == expected


def test_search_form():
    assert T.search_form("  ক‍বে  ১২৩ ABC\n") == "কবে 123 abc"
