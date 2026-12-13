"""Command line for evaluation, gate calibration, demo seeding and token-count checks.

  onechat eval offline   [--out FILE] [--check FILE] [--write-expected FILE]
        In-memory search + hashing embedder. Checks pipeline logic and catches regressions in CI. Its numbers say
        nothing about real retrieval quality.
  onechat eval run       --embedder SPEC [--baseline-embedder SPEC] [--pipelines v2,baseline] [--reranker none|hosted|local]
                         [--gate off|calibrated|profile] [--answers --tenant SLUG] [--corpus DIR] [--out FILE] [--keep]
        Real OpenSearch and real embeddings. Builds throwaway onechat_eval_* indexes, deletes them afterwards.
  onechat eval calibrate --profile NAME [--apply]
        Runs the gold set with the profile's embedder and stores the gate thresholds on the profile with --apply.
  onechat demo seed      --tenant SLUG [--corpus DIR]
        Loads the corpus (documents, FAQ, glossary, entity patterns, settings, gold set) into an approved workspace.
  onechat tokens-check   --model NAME [--corpus DIR]
        Compares the pessimistic token estimate with the model's real tokenizer on the corpus chunks.

Embedder SPEC: hashing:DIM | tei:URL:MODEL:DIM | profile:NAME (an embedding profile; hosted keys come from the
encrypted key store). The baseline's embedder is normally tei:http://embed-baseline:MODEL... serving
sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2 (see README).
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

from ..rag.embedding import HashingEmbedder, TEIEmbedder, suggested_prefixes
from .corpus import DEMO_DIR, load_corpus
from .harness import EvalConfig, build_eval_index, check_regression, eval_index_name, evaluate

OFFLINE_EXPECTED = Path(__file__).with_name("offline_expected.json")


def _print(obj) -> None:
    print(json.dumps(obj, ensure_ascii=False, indent=2, default=str))


def _headline(name: str, report: dict) -> str:
    m = report["metrics"]
    lat = m["latency_ms"].get("retrieval_total", {})
    cal = m.get("calibration_suggestion") or {}
    return (f"{name:9s} recall@5={m['recall_at_5']}  section@5={m['section_recall_at_5']}  MRR@10={m['mrr_at_10']}  "
            f"retrieval p50/p95={lat.get('p50')}/{lat.get('p95')} ms  "
            + (f"gate(calibrated): OOD refusal={cal.get('ood_refusal')} false refusal={cal.get('false_refusal')}" if cal else ""))


# ------------------------------------------------------------------------------------------- offline
async def offline(args) -> int:
    from ..search.memory import MemorySearch
    corpus = load_corpus(args.corpus)
    out: dict = {"note": "offline: in-memory search + hashing embedder; checks logic, not retrieval quality"}
    for pipe in ("baseline", "v2"):
        search, emb = MemorySearch(), HashingEmbedder(384)
        name = eval_index_name(f"offline{pipe}")
        cfg = EvalConfig(pipeline=pipe, label="offline")
        out[pipe] = {"index": await build_eval_index(search, name=name, corpus=corpus, embedder=emb, pipeline=pipe,
                                                     chunk_config=cfg.chunk_config)}
        out[pipe].update(await evaluate(search, name, corpus, emb, cfg))
        cal = out[pipe]["metrics"].get("calibration_suggestion") or {}
        # The previous pipeline had no pre-LLM gate: it sent everything to the model, so it refused nothing here.
        out[pipe]["metrics"]["ood_refusal"] = cal.get("ood_refusal") if pipe == "v2" else "n/a (no gate)"
        out[pipe]["metrics"]["false_refusal"] = cal.get("false_refusal") if pipe == "v2" else "n/a (no gate)"
        print(_headline(pipe, out[pipe]), file=sys.stderr)
    if args.out:
        Path(args.out).write_text(json.dumps(out, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    if args.write_expected:
        expected = {f"{p}.{k}": out[p]["metrics"][k] for p in ("baseline", "v2")
                    for k in ("recall_at_5", "section_recall_at_5", "mrr_at_10")}
        expected["v2.false_refusal"] = out["v2"]["metrics"]["false_refusal"]
        Path(args.write_expected).write_text(json.dumps(expected, indent=2) + "\n")
    if args.check:
        problems = check_regression(out, json.loads(Path(args.check).read_text()))
        if problems:
            print("REGRESSION:\n  " + "\n  ".join(problems), file=sys.stderr)
            return 1
        print("no regression against " + args.check, file=sys.stderr)
    return 0


# ------------------------------------------------------------------------------------------- real stack
async def _embedder(ctx, spec: str, *, truncate: bool = False):
    kind, _, rest = spec.partition(":")
    if kind == "hashing":
        return HashingEmbedder(int(rest or 384)), None
    if kind == "tei":
        # tei:http://host:port:MODEL:DIM — the URL itself contains colons, so split from the right.
        url_model, _, dim = rest.rpartition(":")
        url, _, model = url_model.rpartition(":")
        if not dim.isdigit() or not model or model.isdigit() or not url.startswith("http"):
            raise SystemExit("tei spec: tei:URL:MODEL:DIM, e.g. tei:http://embed:80:BAAI/bge-m3:1024")
        qp, pp = suggested_prefixes(model)
        return TEIEmbedder(ctx.http, base_url=url, model_name=model, dimension=int(dim), query_prefix=qp, passage_prefix=pp,
                           truncate=truncate), None
    if kind == "profile":
        from ..db import queries_rag as R
        from ..services.knowledge import embedder_for, gate_for
        async with ctx.db.platform() as tx:
            row = await tx.one(R.PROFILE_BY_NAME, name=rest)
        if row is None:
            raise SystemExit(f"no embedding profile named {rest!r}")
        return await embedder_for(ctx, row), row | {"gate": gate_for(row)}
    raise SystemExit(f"unknown embedder spec {spec!r}")


async def run_stack(args) -> int:
    from ..core.config import get_settings
    from ..services.context import build_context, close_context
    from ..services.knowledge import reranker_for
    ctx = await build_context(get_settings())
    try:
        corpus = load_corpus(args.corpus)
        llm = None
        if args.answers:
            if not args.tenant:
                raise SystemExit("--answers needs --tenant SLUG (its model chain is used and usage is recorded)")
            llm = await _llm_for(ctx, args.tenant)
        results: dict = {}
        for pipe in args.pipelines.split(","):
            spec = args.baseline_embedder if pipe == "baseline" else args.embedder
            emb, prof = await _embedder(ctx, spec, truncate=(pipe == "baseline"))
            gate = None
            if args.gate == "profile" and prof:
                gate = prof["gate"]
            cfg = EvalConfig(pipeline=pipe, answers=args.answers, gate=gate, label=args.label or "",
                             reranker=await reranker_for(ctx, args.reranker) if pipe == "v2" else None)
            name = eval_index_name(f"{pipe}{emb.model_name}")
            stats = await build_eval_index(ctx.search, name=name, corpus=corpus, embedder=emb, pipeline=pipe,
                                           chunk_config=cfg.chunk_config)
            try:
                rep = await evaluate(ctx.search, name, corpus, emb, cfg, llm=llm)
                rep["index"] = stats
                results[pipe] = rep
                print(_headline(pipe, rep), file=sys.stderr)
            finally:
                if not args.keep:
                    await ctx.search.indices.delete(index=name)
        if args.out:
            Path(args.out).write_text(json.dumps(results, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
        else:
            _print({k: v["metrics"] for k, v in results.items()})
        return 0
    finally:
        await close_context(ctx)


async def _llm_for(ctx, slug: str):
    from ..core.ids import request_id
    from ..db import queries_rag as R
    from ..services.providers import chain_for_tenant, usage_sink
    async with ctx.db.platform() as tx:
        t = await tx.one(R.TENANT_BY_SLUG, slug=slug)
    if not t:
        raise SystemExit(f"no workspace {slug!r}")
    chain = await chain_for_tenant(ctx, str(t["id"]))
    if not chain:
        raise SystemExit("this workspace has no usable model chain")

    def llm(req):
        return ctx.gateway.stream(chain, req, request_id=request_id(), tenant_id=str(t["id"]),
                                  on_usage=usage_sink(ctx, kind="test", channel="eval"))
    return llm


async def calibrate_profile(args) -> int:
    from ..core.config import get_settings
    from ..db import queries_rag as R
    from ..db.engine import jdump
    from ..services import audit
    from ..services.context import build_context, close_context
    ctx = await build_context(get_settings())
    try:
        corpus = load_corpus(args.corpus)
        emb, prof = await _embedder(ctx, f"profile:{args.profile}")
        name = eval_index_name(f"cal{emb.model_name}")
        await build_eval_index(ctx.search, name=name, corpus=corpus, embedder=emb, pipeline="v2",
                               chunk_config=EvalConfig().chunk_config)
        try:
            rep = await evaluate(ctx.search, name, corpus, emb, EvalConfig(pipeline="v2", label="calibration"))
        finally:
            await ctx.search.indices.delete(index=name)
        cal = rep["metrics"]["calibration_suggestion"]
        _print(cal)
        if not cal["meets_2pct_cap"]:
            print("The 2 % false-refusal cap could not be met on this gold set; review before applying.", file=sys.stderr)
        if args.apply:
            async with ctx.db.platform() as tx:
                await tx.one(R.PROFILE_SET_GATE, id=prof["profile_id"], tau_low=cal["tau_low"], tau_high=cal["tau_high"],
                             report=jdump({"metrics": {k: rep["metrics"][k] for k in ("recall_at_5", "mrr_at_10")}, **cal}))
                await audit.platform_event(tx, audit.SYSTEM, "embedding_profile.gate_calibrated", target_type="embedding_profile",
                                           target_id=str(prof["profile_id"]), after=cal)
            print("applied", file=sys.stderr)
        return 0
    finally:
        await close_context(ctx)


async def seed_demo(args) -> int:
    import uuid

    from ..core.config import get_settings
    from ..db import queries_rag as R
    from ..db.engine import jdump
    from ..services import audit, knowledge
    from ..services.context import build_context, close_context
    ctx = await build_context(get_settings())
    try:
        corpus = load_corpus(args.corpus)
        async with ctx.db.platform() as tx:
            t = await tx.one(R.TENANT_BY_SLUG, slug=args.tenant)
        if not t or t["status"] != "active":
            raise SystemExit("the workspace must exist and be active (approved)")
        tid = t["id"]
        actor = audit.SYSTEM
        async with ctx.db.tenant(tid) as tx:
            await tx.run(R.SETTINGS_MERGE_ACTIVE_APP, data=jdump(corpus.tenant.get("settings", {})))
        for g in corpus.tenant.get("glossary", []):
            await knowledge.upsert_glossary(ctx, tid, g, actor)
        for p in corpus.tenant.get("entity_patterns", []):
            await knowledge.upsert_pattern(ctx, tid, p, actor)
        from ..core.errors import Conflict
        from ..services import faqs
        for f in corpus.tenant.get("faq", []):
            try:
                await faqs.create(ctx, tid, f, actor, translate_missing=False)
            except Conflict:
                pass
        setup = await knowledge.load_setup(ctx, tid)
        titles: dict[str, str] = {}
        for d in corpus.docs:
            if d.filename == "faq.md":            # FAQs are stored and indexed by the FAQ service above
                continue
            try:
                r = await knowledge.ingest_parsed(ctx, tid, d.parsed, raw=d.raw, filename=d.filename,
                                                  detected_type=d.detected_type, actor=actor, setup=setup)
                titles[d.parsed.title] = titles[d.filename] = r["document_id"]
                print(f"indexed {d.filename}: {r['children']} chunks", file=sys.stderr)
            except Exception as exc:
                if getattr(exc, "code", "") == "duplicate_document":
                    did = exc.details["document_id"]  # type: ignore[attr-defined]
                    titles[d.parsed.title] = titles[d.filename] = did
                    print(f"skipped {d.filename}: already indexed", file=sys.stderr)
                else:
                    raise
        async with ctx.db.tenant(tid) as tx:
            await tx.run(R.EVAL_Q_DELETE_ALL_APP)
            for g in corpus.gold:
                await tx.run(R.EVAL_Q_INSERT_APP, question=g.q, lang=g.lang, category=g.category,
                             expected_doc_ids=[str(uuid.UUID(titles[x])) for x in g.docs if x in titles],
                             expected_sections=g.sections, expected_facts=jdump(g.facts), must_refuse=g.must_refuse,
                             previous_turn=g.previous)
        print(f"seeded {len(corpus.docs)} documents and {len(corpus.gold)} gold questions", file=sys.stderr)
        return 0
    finally:
        await close_context(ctx)


def tokens_check(args) -> int:
    from ..rag.chunking import Chunker
    from ..rag.tokens import PessimisticCounter, counter_for
    real = counter_for(args.model)
    if real.name.startswith("pessimistic"):
        raise SystemExit("No tokenizer file found. Put the model's tokenizer.json at "
                         "$ONECHAT_TOKENIZER_DIR/<model with / replaced by __>/tokenizer.json and install `tokenizers`.")
    est = PessimisticCounter()
    corpus = load_corpus(args.corpus)
    ratios, over = [], 0
    for d in corpus.docs:
        for c in Chunker().chunk(d.parsed, doc_id=d.filename):
            e, r = est.count(c.text), real.count(c.text)
            ratios.append(e / r if r else 1.0)
            over += e < r
    ratios.sort()
    _print({"chunks": len(ratios), "estimate_over_real_min": round(ratios[0], 3),
            "median": round(ratios[len(ratios) // 2], 3), "max": round(ratios[-1], 3), "chunks_underestimated": over})
    return 1 if over else 0


# ------------------------------------------------------------------------------------------- cache (Phase 4)
async def cache_thresholds(args) -> int:
    from .cache_eval import calibrate_thresholds, load_pairs
    corpus = load_corpus(args.corpus)
    ctx = None
    if args.embedder.startswith("hashing"):
        emb = HashingEmbedder(int(args.embedder.partition(":")[2] or 384))
        prof = None
    else:
        from ..core.config import get_settings
        from ..services.context import build_context
        ctx = await build_context(get_settings())
        emb, prof = await _embedder(ctx, args.embedder)
    try:
        cal = await calibrate_thresholds(emb, load_pairs(args.corpus), corpus.vocab)
        _print({"embedding_model": emb.model_name, "tau": cal.tau, "should_share_hit_rate": cal.should_hit_rate,
                "should_share_pairs": cal.should_pairs, "must_not_share_pairs": cal.must_not_pairs,
                "blocked_by_signature": cal.blocked_by_signature, "max_collision_similarity": cal.max_collision_similarity,
                "should_share_misses": cal.misses[:10]})
        if args.apply and prof and ctx is not None:
            from ..db import queries_cache as QC
            async with ctx.db.platform() as tx:
                await tx.one(QC.PROFILE_SET_CACHE_TAUS, id=prof["profile_id"], tau_faq=cal.tau, tau_l2=cal.tau)
            print("applied to the embedding profile", file=sys.stderr)
        return 0
    finally:
        if ctx is not None:
            from ..services.context import close_context
            await close_context(ctx)


async def bench_offline(args) -> int:
    import uuid

    from ..cache.answer import AnswerService, CacheContext, CachePolicy
    from ..cache.keys import Versions
    from ..cache.store import MemoryCacheStore
    from ..rag.gate import GateConfig
    from ..rag.pipeline import Pipeline, TenantRag
    from ..rag.retrieve import Retriever
    from ..search.memory import MemorySearch
    from .cache_eval import SimulatedLLM, calibrate_thresholds, load_pairs, question_mix, run_bench
    corpus = load_corpus(args.corpus)
    pairs = load_pairs(args.corpus)
    search, emb = MemorySearch(), HashingEmbedder(384)
    name = eval_index_name("bench")
    await build_eval_index(search, name=name, corpus=corpus, embedder=emb, pipeline="v2", chunk_config=EvalConfig().chunk_config)
    cal = await calibrate_thresholds(emb, pairs, corpus.vocab)
    faqs = [{**f, "id": uuid.uuid4(), "aliases": []} for f in corpus.tenant.get("faq", [])]

    async def load_faqs():
        return faqs
    rag = TenantRag(tenant_id=str(uuid.uuid4()), alias=name, company="Acme Cloud", bot_name="Acme Assistant",
                    settings=corpus.tenant.get("settings", {}), vocab=corpus.vocab, gate=GateConfig(0.30, 0.80))
    mix = question_mix(corpus, pairs)
    report: dict = {"note": "offline: in-memory search and cache store, hashing embedder, simulated LLM "
                            f"(first token {args.ttft} s); measures OneChat overhead and hit-rate effect, not provider latency",
                    "users": args.users, "requests_per_user": args.requests, "distinct_questions": len(mix),
                    "semantic_threshold": cal.tau}
    for label, enabled in (("cache_off", False), ("cache_on", True)):
        llm = SimulatedLLM(ttft_s=args.ttft)
        store = MemoryCacheStore()
        cc = CacheContext(tenant_id=rag.tenant_id, versions=Versions(1, 1, 1), model_id="simulated", embed_model=emb.model_name)
        policy = CachePolicy(enabled=enabled, tau_faq=cal.tau, tau_l2=cal.tau)
        res = await run_bench(svc_factory=lambda store=store: AnswerService(store),
                              pipeline_factory=lambda llm=llm: Pipeline(Retriever(search, emb), llm),
                              rag=rag, cc=cc, policy=policy, mix=mix, users=args.users, requests_per_user=args.requests,
                              llm=llm, load_faqs=load_faqs)
        report[label] = res.__dict__
        print(f"{label:9s} requests={res.requests} hit_rate={res.hit_rate} llm_calls={res.llm_calls} errors={res.errors} "
              f"wall={res.wall_s}s", file=sys.stderr)
        for path, m in res.by_path.items():
            print(f"    {path:24s} n={m['n']:5d} share={m['share']:.3f} p50={m['p50_ms']} p95={m['p95_ms']} p99={m['p99_ms']} ms",
                  file=sys.stderr)
    if args.out:
        Path(args.out).write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    return 0


async def bench_stack(args) -> int:
    """Real Redis, OpenSearch and embeddings for a seeded workspace; --mock-llm avoids provider cost."""
    import uuid

    from ..cache.answer import AnswerService
    from ..core.config import get_settings
    from ..db import queries_rag as R
    from ..rag.pipeline import Pipeline
    from ..rag.retrieve import RetrievalConfig, Retriever
    from ..services import knowledge
    from ..services.context import build_context, close_context
    from .cache_eval import SimulatedLLM, load_pairs, question_mix, run_bench
    ctx = await build_context(get_settings())
    try:
        async with ctx.db.platform() as tx:
            t = await tx.one(R.TENANT_BY_SLUG, slug=args.tenant)
        if not t:
            raise SystemExit(f"no workspace {args.tenant!r}")
        setup = await knowledge.load_setup(ctx, t["id"])
        cc, policy, chain = await knowledge.cache_setup(ctx, setup, enabled=True)
        llm = SimulatedLLM(ttft_s=args.ttft) if args.mock_llm else None

        def pipeline_factory():
            if llm is not None:
                return Pipeline(Retriever(ctx.search, setup.embedder, RetrievalConfig(), setup.reranker), llm)
            from ..rag.pipeline import RunResult
            return knowledge.make_pipeline(ctx, setup, request_id=uuid.uuid4().hex, channel="playground", result=RunResult(),
                                           chain=chain)
        corpus = load_corpus(args.corpus)
        res = await run_bench(svc_factory=lambda: AnswerService(ctx.cache, knowledge.singleflight_for(ctx)),
                              pipeline_factory=pipeline_factory, rag=setup.rag, cc=cc, policy=policy,
                              mix=question_mix(corpus, load_pairs(args.corpus)), users=args.users,
                              requests_per_user=args.requests, llm=llm, load_faqs=knowledge.faq_loader(ctx, t["id"]))
        _print(res.__dict__)
        if args.out:
            Path(args.out).write_text(json.dumps(res.__dict__, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
        return 0
    finally:
        await close_context(ctx)


def main(argv: list[str]) -> int:
    p = argparse.ArgumentParser(prog="onechat")
    sub = p.add_subparsers(dest="group", required=True)
    ev = sub.add_parser("eval").add_subparsers(dest="cmd", required=True)
    o = ev.add_parser("offline")
    o.add_argument("--corpus", default=str(DEMO_DIR))
    o.add_argument("--out")
    o.add_argument("--check")
    o.add_argument("--write-expected")
    r = ev.add_parser("run")
    r.add_argument("--corpus", default=str(DEMO_DIR))
    r.add_argument("--embedder", required=True)
    r.add_argument("--baseline-embedder", default="")
    r.add_argument("--pipelines", default="v2")
    r.add_argument("--reranker", default="none", choices=["none", "hosted", "local"])
    r.add_argument("--gate", default="off", choices=["off", "profile"])
    r.add_argument("--answers", action="store_true")
    r.add_argument("--tenant")
    r.add_argument("--label")
    r.add_argument("--out")
    r.add_argument("--keep", action="store_true")
    c = ev.add_parser("calibrate")
    c.add_argument("--profile", required=True)
    c.add_argument("--corpus", default=str(DEMO_DIR))
    c.add_argument("--apply", action="store_true")
    ct = ev.add_parser("cache-thresholds")
    ct.add_argument("--embedder", default="hashing:384")
    ct.add_argument("--corpus", default=str(DEMO_DIR))
    ct.add_argument("--apply", action="store_true")
    bench = sub.add_parser("bench").add_subparsers(dest="cmd", required=True)
    for mode in ("offline", "stack"):
        b = bench.add_parser(mode)
        b.add_argument("--users", type=int, default=50)
        b.add_argument("--requests", type=int, default=20)
        b.add_argument("--ttft", type=float, default=0.8)
        b.add_argument("--corpus", default=str(DEMO_DIR))
        b.add_argument("--out")
        if mode == "stack":
            b.add_argument("--tenant", required=True)
            b.add_argument("--mock-llm", action="store_true")
    demo = sub.add_parser("demo").add_subparsers(dest="cmd", required=True)
    s = demo.add_parser("seed")
    s.add_argument("--tenant", required=True)
    s.add_argument("--corpus", default=str(DEMO_DIR))
    t = sub.add_parser("tokens-check")
    t.add_argument("--model", required=True)
    t.add_argument("--corpus", default=str(DEMO_DIR))
    args = p.parse_args(argv)
    if args.group == "tokens-check":
        return tokens_check(args)
    if args.group == "demo":
        return asyncio.run(seed_demo(args))
    if args.group == "bench":
        return asyncio.run(bench_offline(args) if args.cmd == "offline" else bench_stack(args))
    if args.cmd == "cache-thresholds":
        return asyncio.run(cache_thresholds(args))
    if args.cmd == "offline":
        return asyncio.run(offline(args))
    if args.cmd == "run":
        if "baseline" in args.pipelines and not args.baseline_embedder:
            raise SystemExit("--pipelines with baseline needs --baseline-embedder")
        return asyncio.run(run_stack(args))
    return asyncio.run(calibrate_profile(args))


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
