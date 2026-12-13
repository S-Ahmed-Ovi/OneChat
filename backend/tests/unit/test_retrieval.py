"""Retrieval pipeline on the in-memory engine with the hashing embedder (logic, not quality)."""
from __future__ import annotations

import asyncio
import math
import uuid

import pytest

from onechat.rag.chunking import ChunkConfig, Chunker
from onechat.rag.document import parse_markdown
from onechat.rag.embedding import HashingEmbedder
from onechat.rag.gate import GateConfig, calibrate, decide
from onechat.rag.indexer import index_chunks
from onechat.rag.query import Vocabulary, analyze
from onechat.rag.rerank import GuardedReranker, LexicalReranker, RerankOutcome
from onechat.rag.retrieve import Evidence, RetrievalConfig, Retriever, build_msearch, cosine_from_knn_score, mmr
from onechat.search.mapping import EmbeddingSpec
from onechat.search.memory import MemorySearch, knn_score_from_inner_product
from onechat.search.provisioning import provision_index
from onechat.search.resolver import ShardBudget, alias_name

TID = str(uuid.uuid4())
EMB = HashingEmbedder(256)
VOCAB = Vocabulary.from_rows(
    [{"canonical": "refund", "variants_roman": ["ferot"], "variants_bn": ["রিফান্ড", "ফেরত"], "expand_bn": "রিফান্ড",
      "expand_en": "refund", "in_scope": True}],
    [{"name": "plan", "kind": "keywords", "keywords": ["Starter", "Growth"], "normalize": "lower"}])

DOCS = {
    "billing": """# Billing and refunds
## Refunds
Monthly plans can be refunded within 7 days of payment. Annual plans can be refunded within 30 days of payment.
Refunds are returned to the original payment method within 10 working days.
## রিফান্ড
মাসিক প্ল্যানে পেমেন্টের ৭ দিনের মধ্যে রিফান্ড পাওয়া যায়। বার্ষিক প্ল্যানে ৩০ দিনের মধ্যে রিফান্ড পাওয়া যায়।
""",
    "plans": """# Plans and pricing
## Starter
The Starter plan costs 1,200 BDT per month and includes 20 GB SSD storage and 1 website.
## Growth
The Growth plan costs 4,500 BDT per month and includes 100 GB SSD storage and 10 websites.
""",
    "support": """# Support
## Hours
Support is available every day from 9 AM to 11 PM Bangladesh time by chat and email.
## Response times
Urgent tickets get a first response within 1 hour on the Growth plan.
""",
}


@pytest.fixture(scope="module")
def world():
    search = MemorySearch()

    async def setup():
        await provision_index(search, tenant_id=TID, generation=1,
                              embedding=EmbeddingSpec("p", EMB.model_name, EMB.dimension), budget=ShardBudget(heap_gb=4))
        chunker = Chunker(ChunkConfig(min_tokens=10))
        for did, md in DOCS.items():
            doc = parse_markdown(md)
            await index_chunks(search, alias_name(TID), tenant_id=TID, doc_id=did, doc_title=doc.title, source_type="upload",
                               chunks=chunker.chunk(doc, doc_id=did), embedder=EMB, vocab=VOCAB)
    asyncio.run(setup())
    return search


def run(c):
    return asyncio.run(c)


def test_knn_score_round_trip():
    for ip in (-0.9, -0.2, 0.0, 0.01, 0.37, 0.99):
        assert math.isclose(cosine_from_knn_score(knn_score_from_inner_product(ip)), ip, abs_tol=1e-9)


def test_one_msearch_with_three_lists_and_entity_boost(world):
    a = analyze("Growth plan er dam koto?", vocab=VOCAB)
    body, names = build_msearch("alias", a, [0.0] * 4, RetrievalConfig())
    assert names == ["knn", "bm25_raw", "bm25_exp"] and len(body) == 6
    should = body[5]["query"]["bool"]["should"]
    assert {"term": {"entities": {"value": "growth", "boost": 2.0}}} in should
    world.calls.clear()
    r = run(Retriever(world, EMB).retrieve(alias_name(TID), a))
    assert world.calls == ["msearch", "mget"]
    assert r.hits[0].doc_id == "plans" and "Growth" in r.hits[0].section_path
    assert r.contexts[0].sid == "S1" and "4,500" in r.contexts[0].text
    assert r.evidence.ent and r.evidence.cos1 > 0


def test_banglish_finds_bangla_section_through_transliteration_and_glossary(world):
    a = analyze("refund ferot kotodin lage?", vocab=VOCAB)
    r = run(Retriever(world, EMB).retrieve(alias_name(TID), a))
    assert r.hits[0].doc_id == "billing"
    assert r.evidence.scope and r.evidence.lex > 0


def test_parent_text_is_sent_not_child(world):
    a = analyze("When is support available?", vocab=VOCAB)
    r = run(Retriever(world, EMB).retrieve(alias_name(TID), a))
    top = r.contexts[0]
    assert top.doc_title == "Support" and top.text.startswith("Support > ")


def test_mmr_spreads_across_documents(world):
    a = analyze("refund plans support", vocab=VOCAB)
    r = run(Retriever(world, EMB, RetrievalConfig(final_children=3)).retrieve(alias_name(TID), a))
    assert len({h.doc_id for h in r.hits}) >= 2
    assert mmr([], 3, 0.7) == []


class SlowReranker:
    name = "slow"

    def __init__(self, delay):
        self.delay = delay

    async def scores(self, a, hits):
        await asyncio.sleep(self.delay)
        return [1.0] * len(hits)


class BrokenReranker:
    name = "broken"

    async def scores(self, a, hits):
        raise ConnectionError("down")


class BusyReranker(SlowReranker):
    busy = True


def test_reranker_timeout_error_and_busy_fall_back_to_lexical(world):
    a = analyze("refund", vocab=VOCAB)

    async def go(rr):
        return await Retriever(world, EMB, reranker=rr).retrieve(alias_name(TID), a)
    r = run(go(GuardedReranker(SlowReranker(0.5), timeout_s=0.05)))
    assert (r.reranker, r.rerank_fallback) == ("lexical", "timeout") and r.timings["rerank"] < 300
    r = run(go(GuardedReranker(BrokenReranker())))
    assert (r.reranker, r.rerank_fallback) == ("lexical", "error:ConnectionError")
    r = run(go(GuardedReranker(BusyReranker(5))))
    assert (r.reranker, r.rerank_fallback) == ("lexical", "busy")
    r = run(go(GuardedReranker(SlowReranker(0))))
    assert r.reranker == "slow" and r.rerank_fallback is None


def test_lexical_reranker_prefers_coverage():
    from onechat.rag.retrieve import Hit
    a = analyze("Starter plan storage", vocab=VOCAB)
    good = Hit("1", "d", None, "Plans", "Starter", None, "Plans > Starter\nStarter includes 20 GB storage", "Plans > Starter", "upload", 0)
    bad = Hit("2", "d", None, "Support", "Hours", None, "Support > Hours\nSupport every day", "Support > Hours", "upload", 0)
    s = run(LexicalReranker().scores(a, [good, bad]))
    assert s[0] > s[1] and 0 <= s[1] <= 1
    assert isinstance(run(GuardedReranker(LexicalReranker()).rerank(a, [good])), RerankOutcome)


@pytest.mark.parametrize("ev,decision,rule", [
    (Evidence(0.85, 0.0, False, False, False), "pass", "cos_high"),
    (Evidence(0.50, 0.6, True, False, False), "pass", "cos_low+lex"),
    (Evidence(0.50, 0.0, True, False, True), "pass", "cos_low+entity"),
    (Evidence(0.50, 0.3, True, True, False), "pass", "cos_low+scope"),
    (Evidence(0.50, 0.3, True, False, False), "refuse", "below_thresholds"),
    (Evidence(0.30, 1.0, True, True, True), "refuse", "below_thresholds"),
])
def test_gate_rules(ev, decision, rule):
    d = decide(ev, GateConfig(0.45, 0.80))
    assert (d.decision, d.rule) == (decision, rule)


def test_gate_never_uses_rrf():
    import inspect

    from onechat.rag import gate
    assert "rrf" not in inspect.getsource(gate.decide)


def test_calibration_respects_false_refusal_cap():
    ins = [(Evidence(0.55 + i * 0.004, 0.6, True, False, False), True) for i in range(100)]
    outs = [(Evidence(0.20 + i * 0.004, 0.1, True, False, False), False) for i in range(50)]
    cal = calibrate(ins + outs)
    assert cal.false_refusal <= 0.02 and cal.ood_refusal == 1.0
    assert 0.40 <= cal.config.tau_low <= 0.55
    # impossible cap: overlapping distributions still return the least-harmful setting, and say so via numbers
    mixed = [(Evidence(0.5, 0.1, True, False, False), True), (Evidence(0.5, 0.1, True, False, False), False)]
    cal2 = calibrate(mixed, max_false_refusal=0.0)
    assert cal2.false_refusal == 0.0 and cal2.ood_refusal == 0.0
