from __future__ import annotations

import pytest

from onechat.rag.query import Vocabulary, analyze, classify_intent, extract_entities, resolve_followup

VOCAB = Vocabulary.from_rows(
    [
        {"canonical": "refund", "variants_en": ["money back", "refunds"], "variants_roman": ["ferot", "taka ferot"],
         "variants_bn": ["রিফান্ড", "টাকা ফেরত"], "expand_bn": "রিফান্ড ফেরত", "expand_en": "refund policy", "in_scope": True},
        {"canonical": "Growth plan", "variants_en": ["growth"], "variants_roman": [], "variants_bn": ["গ্রোথ"],
         "expand_bn": "গ্রোথ প্ল্যান", "expand_en": "", "in_scope": True},
    ],
    [
        {"name": "invoice", "kind": "regex", "pattern": r"\bINV[-\s]?\d{4,8}\b", "normalize": "upper_nospace", "mode": "boost"},
        {"name": "region", "kind": "keywords", "keywords": ["Dhaka", "Singapore"], "normalize": "lower", "mode": "filter"},
    ],
)


@pytest.mark.parametrize("q,intent", [
    ("How much is the Growth plan?", "numeric_exact"),
    ("গ্রোথ প্ল্যানের দাম কত?", "numeric_exact"),
    ("refund pete kotodin lage?", "numeric_exact"),
    ("How do I add a custom domain?", "howto"),
    ("কীভাবে ব্যাকআপ রিস্টোর করব?", "howto"),
    ("domain kivabe add korbo", "howto"),
    ("What is a snapshot?", "definition"),
    ("স্ন্যাপশট মানে কী?", "definition"),
    ("Tell me about the Dhaka region", "lookup"),
    ("hello", "smalltalk"),
    ("ধন্যবাদ", "smalltalk"),
    ("thanks a lot", "smalltalk"),
    ("hello, what is the refund policy?", "definition"),
])
def test_intent(q, intent):
    assert classify_intent(q) == intent


def test_glossary_expansion_banglish_and_scope():
    a = analyze("taka ferot kivabe pabo?", vocab=VOCAB)
    assert a.language.reply == "bn" and a.intent == "howto"
    assert a.glossary == ["refund"] and a.scope_hit
    assert "রিফান্ড" in a.expansion_terms and "টাকা" in a.expansion_terms
    assert a.lexical.startswith("taka ferot")
    assert "রিফান্ড" in a.embed_text


def test_english_question_is_not_transliterated():
    a = analyze("How long does a refund take?", vocab=VOCAB)
    assert a.language.reply == "en"
    assert not any("ঀ" <= ch <= "৿" for ch in " ".join(a.expansion_terms).replace("রিফান্ড", "").replace("ফেরত", ""))
    assert "policy" in a.expansion_terms


def test_entities_regex_and_keywords():
    assert extract_entities("Where is inv 004512? Also the Dhaka region", VOCAB) == [("invoice", "INV-004512"), ("region", "dhaka")]
    assert extract_entities("nothing here", VOCAB) == []


def test_broken_tenant_regex_is_ignored():
    v = Vocabulary.from_rows([], [{"name": "bad", "kind": "regex", "pattern": "(unclosed"}])
    assert extract_entities("anything", v) == []


@pytest.mark.parametrize("q,prev,is_fu,reason", [
    ("and the Starter?", "What is the price of the Growth plan?", True, "connector"),
    ("আর স্টার্টার?", "গ্রোথ প্ল্যানের দাম কত?", True, "connector"),
    ("how long does it take?", "Do you offer refunds?", True, "pronoun"),
    ("kobe?", "refund kivabe pabo", True, "no_topic"),
    ("What is the price of the Growth plan?", "Do you offer refunds?", False, ""),
    ("and the Starter?", None, False, ""),
])
def test_followups(q, prev, is_fu, reason):
    fu = resolve_followup(q, prev, VOCAB)
    assert (fu.is_followup, fu.reason) == (is_fu, reason)


def test_followup_standalone_keeps_both_topics():
    a = analyze("and the Starter?", vocab=VOCAB, previous_question="What is the price of the Growth plan?", previous_reply="en")
    assert a.followup.is_followup
    assert a.lexical.split()[:1] == ["starter"] and "growth" in a.lexical and "price" in a.lexical
    assert a.intent == "numeric_exact" and a.language.reply == "en"


def test_debug_payload_shape():
    d = analyze("AB-1 er fee koto?", vocab=VOCAB).as_debug()
    assert d["lang"]["reply"] == "bn" and d["intent"] == "numeric_exact" and "AB-1" in d["entities"]
