from __future__ import annotations

import random

import pytest

from onechat.rag.chunking import ChunkConfig, Chunker, split_sentences
from onechat.rag.document import parse_delimited, parse_markdown
from onechat.rag.tokens import PessimisticCounter

COUNTER = PessimisticCounter()


def test_sentence_split_bangla_english_numbers_abbreviations():
    s = "রিফান্ড ৭ দিনের মধ্যে দেওয়া হয়। বার্ষিক প্ল্যানে ৩০ দিন! Price is 1.5 USD per GB. See e.g. the table. Done?"
    assert split_sentences(s) == [
        "রিফান্ড ৭ দিনের মধ্যে দেওয়া হয়।", "বার্ষিক প্ল্যানে ৩০ দিন!", "Price is 1.5 USD per GB.",
        "See e.g. the table.", "Done?"]


DOC = """# Billing guide

## Refunds
<!-- page: 2 -->
Monthly plans can be refunded within 7 days of payment. Annual plans can be refunded within 30 days.
Refunds go back to the original payment method.

### Exceptions
Domain registrations are not refundable.

## Payment methods
- bKash
- Card (Visa, Mastercard)
- Bank transfer

| Plan | Price (BDT) | Storage |
|---|---|---|
| Starter | 1,200 | 20 GB |
| Growth | 4,500 | 100 GB |
"""


def test_markdown_structure_headers_and_parents():
    doc = parse_markdown(DOC)
    assert doc.title == "Billing guide"
    chunks = Chunker(ChunkConfig(min_tokens=5)).chunk(doc, doc_id="d1")
    children = [c for c in chunks if c.kind == "child"]
    parents = {c.chunk_id: c for c in chunks if c.kind == "parent"}
    refunds = next(c for c in children if c.section_path == ["Refunds"])
    assert refunds.context_header == "Billing guide > Refunds > Page 2"
    assert refunds.text.startswith("Billing guide > Refunds > Page 2\n")
    assert refunds.page == 2 and "7" in refunds.numbers
    exceptions = next(c for c in children if c.section_path == ["Refunds", "Exceptions"])
    assert exceptions.context_header.startswith("Billing guide > Refunds > Exceptions")
    pay = next(c for c in children if c.section_path == ["Payment methods"])
    assert "• bKash" in pay.body and "| Plan | Price (BDT) | Storage |" in pay.body
    assert all(c.parent_id in parents for c in children)
    assert [c.seq for c in children] == sorted(c.seq for c in children)


def test_small_sections_merge_forward():
    chunks = Chunker(ChunkConfig(min_tokens=60)).chunk(parse_markdown(DOC), doc_id="d1")
    exceptions = [c for c in chunks if c.kind == "child" and c.section_path[:1] == ["Refunds"]]
    # "Refunds" body is below 60 estimated tokens, so it carries into "Exceptions" with its title kept as text
    assert any("Refunds:" in c.body and "not refundable" in c.body for c in exceptions)


@pytest.mark.parametrize("seed", range(20))
def test_never_over_hard_max_and_overlap_removed_in_parent(seed):
    rnd = random.Random(seed)
    words = ["ক্লাউড", "সার্ভার", "ব্যাকআপ", "plan", "storage", "1,200", "রিফান্ড", "দিন", "policy", "SSL", "৪৫০০"]
    paras = []
    for _ in range(rnd.randint(3, 12)):
        sents = [" ".join(rnd.choice(words) for _ in range(rnd.randint(3, 40))) + rnd.choice(["।", ".", "?"])
                 for _ in range(rnd.randint(1, 15))]
        paras.append(" ".join(sents))
    if seed % 5 == 0:
        paras.append(" ".join(rnd.choice(words) for _ in range(900)))          # one huge sentence
    md = "# Random\n\n## Section\n\n" + "\n\n".join(paras)
    cfg = ChunkConfig(target_tokens=200, hard_max=260, min_tokens=10, parent_max=700)
    chunks = Chunker(cfg).chunk(parse_markdown(md), doc_id="r")
    children = [c for c in chunks if c.kind == "child"]
    assert children
    for c in children:
        assert COUNTER.count(c.text) <= cfg.hard_max
    for p in (c for c in chunks if c.kind == "parent"):
        kids = [c for c in children if c.parent_id == p.chunk_id]
        for k in kids[1:]:
            if k.overlap:
                assert p.body.count(k.overlap) == 1 or len(k.overlap) < 12


def test_table_split_repeats_header():
    rows = "\n".join(f"| R{i} | {i * 100} | note {i} |" for i in range(200))
    md = f"# T\n\n## Prices\n\n| Item | Price | Note |\n|---|---|---|\n{rows}\n"
    chunks = Chunker(ChunkConfig(target_tokens=150, hard_max=200, min_tokens=5)).chunk(parse_markdown(md), doc_id="t")
    tables = [c for c in chunks if c.kind == "child"]
    assert len(tables) > 3
    assert all("| Item | Price | Note |" in c.body for c in tables)
    seen = [line for c in tables for line in c.body.split("\n") if line.startswith("| R")]
    assert len(seen) == len(set(seen)) == 200


def test_csv_row_groups_with_headers_and_summary():
    lines = ["Region,City,Price per GB (BDT),Status"] + [
        f"{'Asia' if i % 2 else 'Europe'},City{i},{i * 2},{'active' if i % 3 else 'planned'}" for i in range(120)]
    doc = parse_delimited("\n".join(lines), title="Regions.csv", sheet="Regions")
    chunks = Chunker(ChunkConfig(target_tokens=150, hard_max=200)).chunk(doc, doc_id="c")
    children = [c for c in chunks if c.kind == "child"]
    summary = children[0].body
    assert summary.startswith("Sheet Regions: 120 rows. Columns: Region, City, Price per GB (BDT), Status.")
    assert "Region values: Europe, Asia." in summary and "Status values:" in summary
    for c in children[1:]:
        assert all(line.startswith("Region: ") for line in c.body.split("\n"))
        assert c.sheet == "Regions" and c.parent_id == "c:p1"
    assert sum(c.body.count("City: ") for c in children[1:]) == 120


def test_config_refuses_limits_too_close_to_model():
    with pytest.raises(ValueError):
        ChunkConfig(hard_max=512, model_limit=512).validate()
    with pytest.raises(ValueError):
        ChunkConfig(target_tokens=600, hard_max=500).validate()


def test_bangla_page_header():
    md = "# নির্দেশিকা\n\n<!-- page: 12 -->\n## ফি\n\nনিবন্ধন ফি ৫০০ টাকা। নবায়ন ফি ৩০০ টাকা। এটি প্রতি বছর দিতে হয়।"
    c = next(c for c in Chunker(ChunkConfig(min_tokens=1)).chunk(parse_markdown(md), doc_id="b") if c.kind == "child")
    assert c.context_header == "নির্দেশিকা > ফি > পৃষ্ঠা ১২" and c.language == "bn" and c.numbers == ["500", "300"]
