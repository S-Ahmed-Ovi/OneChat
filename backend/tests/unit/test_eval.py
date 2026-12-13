from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from onechat.eval import cli as eval_cli
from onechat.eval.baseline import CHUNK_CHARS, baseline_chunks
from onechat.eval.corpus import load_corpus
from onechat.eval.harness import check_regression, pctl


def test_demo_corpus_and_gold_set_are_consistent():
    corpus = load_corpus()
    titles = {d.parsed.title for d in corpus.docs} | {d.filename for d in corpus.docs}
    assert len(corpus.docs) == 8 and len(corpus.gold) == 78
    for g in corpus.gold:
        assert g.must_refuse or g.docs, g.q
        assert all(d in titles for d in g.docs), g.q
    assert sum(g.must_refuse for g in corpus.gold) >= 10
    assert {g.lang for g in corpus.gold} == {"en", "bn", "banglish", "mixed"}


def test_baseline_chunks_are_character_windows_without_headers():
    corpus = load_corpus()
    doc = next(d for d in corpus.docs if d.filename == "plans-and-pricing.md")
    chunks = baseline_chunks(doc.parsed, doc_id="x")
    assert all(len(c.text) <= CHUNK_CHARS and c.context_header == "" and c.parent_id is None for c in chunks)
    assert len(chunks) >= 2


def test_offline_run_has_no_regression(tmp_path: Path):
    class A:
        corpus = str(eval_cli.DEMO_DIR)
        out = str(tmp_path / "r.json")
        check = str(eval_cli.OFFLINE_EXPECTED)
        write_expected = None
    assert asyncio.run(eval_cli.offline(A)) == 0
    r = json.loads((tmp_path / "r.json").read_text())
    assert r["v2"]["metrics"]["recall_at_5"] >= r["baseline"]["metrics"]["recall_at_5"]
    assert r["baseline"]["metrics"]["ood_refusal"] == "n/a (no gate)"


def test_regression_check_floors_and_ceiling():
    cur = {"v2": {"metrics": {"recall_at_5": 0.90, "false_refusal": 0.05}}}
    assert check_regression(cur, {"v2.recall_at_5": 0.91}) == []
    assert check_regression(cur, {"v2.recall_at_5": 0.95})[0].startswith("v2.recall_at_5")
    assert check_regression(cur, {"v2.false_refusal": 0.02})[0].startswith("v2.false_refusal")
    assert check_regression(cur, {"baseline.mrr_at_10": 0.5}) == ["baseline.mrr_at_10: missing"]


def test_percentiles():
    assert pctl([], 50) is None
    assert pctl([10, 20, 30, 40], 50) == 25.0 and pctl([5], 95) == 5.0


@pytest.mark.parametrize("spec,ok", [
    ("tei:http://embed:80:BAAI/bge-m3:1024", True), ("tei:http://embed:BAAI/bge-m3:1024", True),
    ("tei:http://embed:80:1024", False), ("tei:embed:m:12", False),
])
def test_tei_spec_parsing(spec, ok):
    class Ctx:
        http = None
    if ok:
        emb, _ = asyncio.run(eval_cli._embedder(Ctx, spec))
        assert emb.model_name == "BAAI/bge-m3" and emb.dimension == 1024 and emb._url.endswith("/embed")
    else:
        with pytest.raises(SystemExit):
            asyncio.run(eval_cli._embedder(Ctx, spec))


def test_cache_threshold_calibration_blocks_every_must_not_pair():
    from onechat.cache import keys as K
    from onechat.eval.cache_eval import calibrate_thresholds, load_pairs
    from onechat.rag.embedding import HashingEmbedder
    from onechat.rag.query import analyze
    corpus = load_corpus()
    pairs = load_pairs(eval_cli.DEMO_DIR)
    emb = HashingEmbedder(384)
    cal = asyncio.run(calibrate_thresholds(emb, pairs, corpus.vocab))
    assert cal.blocked_by_signature >= 8 and 0.85 <= cal.tau <= 0.995
    # no must-not pair can collide: either the signature differs or the similarity is below the threshold
    for a, b in pairs["must_not_share"]:
        va, vb = asyncio.run(emb.embed([analyze(a, vocab=corpus.vocab).embed_text, analyze(b, vocab=corpus.vocab).embed_text],
                                       kind="query")).vectors
        same_sig = K.signature(analyze(a, vocab=corpus.vocab)) == K.signature(analyze(b, vocab=corpus.vocab))
        assert not same_sig or sum(x * y for x, y in zip(va, vb, strict=True)) < cal.tau, (a, b)


def test_small_bench_shows_cache_effect(tmp_path):
    class A:
        users, requests, ttft = 5, 8, 0.01
        corpus = str(eval_cli.DEMO_DIR)
        out = str(tmp_path / "b.json")
    assert asyncio.run(eval_cli.bench_offline(A)) == 0
    r = json.loads((tmp_path / "b.json").read_text())
    assert r["cache_on"]["errors"] == 0 and r["cache_off"]["errors"] == 0
    assert r["cache_on"]["llm_calls"] < r["cache_off"]["llm_calls"] and r["cache_on"]["hit_rate"] > 0
