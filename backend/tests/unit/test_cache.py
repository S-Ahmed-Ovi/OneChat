"""Caching on the in-memory store (the same contract runs against Redis 8 on the test stack)."""
from __future__ import annotations

import asyncio
import json
import uuid

import pytest

from onechat.cache import keys as K
from onechat.cache.answer import AnswerService, CacheContext, CachePolicy, Outcome, cacheable
from onechat.cache.singleflight import SingleFlight
from onechat.cache.store import MemoryCacheStore
from onechat.llm.types import Finished, TextDelta
from onechat.rag.gate import GateConfig
from onechat.rag.pipeline import Pipeline, RunResult, TenantRag
from onechat.rag.query import analyze
from onechat.rag.retrieve import Retriever
from onechat.search.resolver import alias_name

from .test_pipeline import ScriptLLM
from .test_retrieval import EMB, TID, VOCAB, world  # noqa: F401


def run(c):
    return asyncio.run(c)


class SlowLLM(ScriptLLM):
    def __call__(self, req):
        self.requests.append(req)

        async def gen():
            await asyncio.sleep(0.05)
            for c in self.chunks:
                yield TextDelta(c)
            yield Finished("stop")
        return gen()


def rag(**kw):
    base = dict(tenant_id=TID, alias=alias_name(TID), company="Acme Cloud", bot_name="Acme Assistant", vocab=VOCAB,
                gate=GateConfig(0.0, 0.99, lex_min=0.0))
    base.update(kw)
    return TenantRag(**base)


def cc(v=(1, 1, 1), tid=TID, model="m1"):
    return CacheContext(tenant_id=tid, versions=K.Versions(*v), model_id=model, embed_model=EMB.model_name)


ANSWER = ("The Growth plan costs ", "4,500 BDT per month [S1].")
FAQS = [{"id": uuid.uuid4(), "question_en": "Do you offer a free trial?", "question_bn": "ফ্রি ট্রায়াল আছে কি?",
         "answer_en": "There is no free trial.", "answer_bn": "ফ্রি ট্রায়াল নেই।", "aliases": ["free trial available"]}]


async def ask(svc, search, llm, q, *, c=None, policy=None, faqs=None, **kw):
    out = Outcome()
    pipeline = Pipeline(Retriever(search, EMB), llm)

    async def load():
        return faqs or []
    events = [e async for e in svc.answer(pipeline, rag(), c or cc(), policy or CachePolicy(tau_faq=0.99, tau_l2=0.995), q,
                                          outcome=out, load_faqs=load if faqs else None, **kw)]
    return events, out


def text(events):
    return "".join(e["text"] for e in events if e["type"] == "delta")


# ------------------------------------------------------------------------------------------- keys & guards
def test_signature_separates_numbers_codes_entities_and_negation():
    s = lambda q: K.signature(analyze(q, vocab=VOCAB))  # noqa: E731
    assert s("Extra charge for DC-1?") != s("Extra charge for DC-3?")
    assert s("price of Growth plan") != s("price of Starter plan")
    assert s("Is a refund possible with the annual plan?") != s("Is a refund possible without the annual plan?")
    assert s("৫০০ টাকা ফি") == s("500 taka fee")
    assert s("what are your support hours") == "none"


@pytest.mark.parametrize("q,pii", [("my email is a.b@example.com", True), ("call me on 01712345678", True),
                                   ("account 123456789012", True), ("Growth plan costs 4,500?", False)])
def test_personal_data(q, pii):
    assert K.has_personal_data(q) is pii


def test_keys_are_tenant_scoped_and_versioned():
    a, b = str(uuid.uuid4()), str(uuid.uuid4())
    v1, v2 = K.Versions(1, 1, 1), K.Versions(2, 1, 1)
    assert K.l1_key(a, "q", "en", v1, "m") != K.l1_key(b, "q", "en", v1, "m")
    assert K.l1_key(a, "q", "en", v1, "m") != K.l1_key(a, "q", "en", v2, "m")
    assert K.l1_key(a, "q", "en", v1, "m") != K.l1_key(a, "q", "bn", v1, "m")
    assert K.l1_key(a, "What is X?", "en", v1, "m") == K.l1_key(a, "what  is x", "en", v1, "m")
    assert K.l1_key(a, "q", "en", v1, "m").startswith(f"t:{{{a}}}:")


def test_cacheable_rules():
    r = RunResult(outcome="answered", sources=[{"cited": True}], finish_reason="stop", verified=True)
    assert cacheable(r) == 1
    for bad in (dict(finish_reason="length"), dict(verified=False), dict(sources=[{"cited": False}])):
        assert cacheable(RunResult(**{**r.__dict__, **bad})) is None
    assert cacheable(RunResult(outcome="out_of_scope")) == 2 and cacheable(RunResult(outcome="no_answer")) == 2
    for o in ("error", "truncated", "smalltalk"):
        assert cacheable(RunResult(outcome=o)) is None


# ------------------------------------------------------------------------------------------- layers
def test_l1_hit_after_first_answer_and_invalidation_by_version(world):  # noqa: F811
    store, svc, llm = MemoryCacheStore(), None, ScriptLLM(*ANSWER)
    svc = AnswerService(store)
    ev1, o1 = run(ask(svc, world, llm, "How much is the Growth plan?"))
    assert o1.layer is None and o1.cached_write and len(llm.requests) == 1
    ev2, o2 = run(ask(svc, world, llm, "how much is the growth plan"))
    assert o2.layer == "l1" and len(llm.requests) == 1 and text(ev2) == text(ev1)
    assert [e["type"] for e in ev2][0] == "meta" and ev2[-1]["cache"] == "l1" and ev2[-2]["type"] == "sources"
    assert 1 < sum(e["type"] == "delta" for e in ev2) <= 6
    # kb bump → old entry unreachable
    _, o3 = run(ask(svc, world, llm, "How much is the Growth plan?", c=cc((2, 1, 1))))
    assert o3.layer is None and len(llm.requests) == 2
    # other tenant never sees it
    _, o4 = run(ask(svc, world, llm, "How much is the Growth plan?", c=cc(tid=str(uuid.uuid4()))))
    assert o4.layer is None


def test_l2_semantic_hit_respects_signature_and_threshold(world):  # noqa: F811
    store, llm = MemoryCacheStore(), ScriptLLM("Singapore costs 500 BDT extra [S1].")
    svc = AnswerService(store)
    loose = CachePolicy(tau_faq=0.99, tau_l2=0.30)
    run(ask(svc, world, llm, "What is the extra charge for the DC-3 data centre?", policy=loose))
    _, o = run(ask(svc, world, llm, "Extra charge for the DC-3 data centre, what is it?", policy=loose))
    assert o.layer == "l2" and len(llm.requests) == 1
    # a different code never matches, even with the threshold at its loosest
    _, o = run(ask(svc, world, llm, "What is the extra charge for the DC-1 data centre?",
                   policy=CachePolicy(tau_faq=0.99, tau_l2=-1.0)))
    assert o.layer is None and len(llm.requests) == 2
    # a strict threshold refuses the paraphrase
    _, o = run(ask(svc, world, llm, "DC-3 data centre extra charge please", policy=CachePolicy(tau_faq=0.99, tau_l2=0.9999)))
    assert o.layer is None


def test_faq_exact_and_semantic_answer_in_the_user_language(world):  # noqa: F811
    store, llm = MemoryCacheStore(), ScriptLLM("x")
    svc = AnswerService(store)
    ev, o = run(ask(svc, world, llm, "do you offer a free trial", faqs=FAQS))
    assert o.layer == "faq_exact" and text(ev) == "There is no free trial." and llm.requests == []
    ev, o = run(ask(svc, world, llm, "ফ্রি ট্রায়াল আছে কি?", faqs=FAQS))
    assert o.layer == "faq_exact" and text(ev) == "ফ্রি ট্রায়াল নেই।"
    ev, o = run(ask(svc, world, llm, "Is a free trial offered?", faqs=FAQS, policy=CachePolicy(tau_faq=0.3, tau_l2=0.999)))
    assert o.layer == "faq_semantic" and text(ev) == "There is no free trial." and llm.requests == []


@pytest.mark.parametrize("q,reason", [("my number is 01712345678, what is the Growth price?", "personal_data"),
                                      ("hello", "smalltalk")])
def test_bypass_reads_and_writes(world, q, reason):  # noqa: F811
    store, llm = MemoryCacheStore(), ScriptLLM(*ANSWER)
    svc = AnswerService(store)
    run(ask(svc, world, llm, q))
    _, o = run(ask(svc, world, llm, q))
    assert o.bypass == reason and o.layer is None and not o.cached_write


def test_disabled_policy_for_draft_styles(world):  # noqa: F811
    store, llm = MemoryCacheStore(), ScriptLLM(*ANSWER)
    svc = AnswerService(store)
    run(ask(svc, world, llm, "How much is the Growth plan?", policy=CachePolicy(enabled=False)))
    assert store.kv == {} or not any(":l1:" in k for k in store.kv)


def test_errors_and_unverified_numbers_are_not_cached_but_clean_fallbacks_are(world):  # noqa: F811
    store = MemoryCacheStore()
    svc = AnswerService(store)
    _, o = run(ask(svc, world, ScriptLLM("x", error_after=0), "What storage does Growth include?"))
    assert o.result.outcome == "error" and not o.cached_write
    _, o = run(ask(svc, world, ScriptLLM("Growth costs 9,999 BDT [S1]."), "How much is the Growth plan?"))
    assert o.result.outcome == "no_answer" and o.cached_write          # clean fallback, short TTL
    l1 = [k for k in store.kv if ":l1:" in k]
    assert len(l1) == 1 and store.kv[l1[0]][1] - store.clock() <= 600 + 1


def test_singleflight_in_process_runs_the_pipeline_once(world):  # noqa: F811
    store, llm = MemoryCacheStore(), SlowLLM(*ANSWER)
    svc = AnswerService(store)

    async def many():
        return await asyncio.gather(*[ask(svc, world, llm, "What storage does the Growth plan include?") for _ in range(6)])
    results = run(many())
    assert len(llm.requests) == 1
    answers = {text(ev) for ev, _ in results}
    assert answers == {"".join(ANSWER)}
    assert sum(o.follower for _, o in results) == 5 and all(o.result.outcome == "answered" for _, o in results)


def test_singleflight_across_processes_and_takeover():
    store = MemoryCacheStore()
    a, b = SingleFlight(store, wait_s=0.3), SingleFlight(store, wait_s=0.3)
    calls = []

    def producer(name, delay=0.05, die=False):
        async def gen():
            calls.append(name)
            yield {"type": "status", "stage": "searching"}
            await asyncio.sleep(delay)
            if die:
                raise RuntimeError("leader crashed")
            yield {"type": "delta", "text": "hi"}
            yield {"type": "done", "outcome": "answered"}
        return gen

    async def collect(sf, prod):
        return [e async for e in sf.run("t:{x}:sf:1", prod)]

    async def both():
        return await asyncio.gather(collect(a, producer("A")), collect(b, producer("B")))
    ra, rb = run(both())
    assert calls == ["A"] and ra == rb and b.stats["remote_follower"] == 1

    async def crash():
        async def lead():
            try:
                return await collect(a, producer("A2", delay=1.0))
            except Exception:
                return "crashed"
        t = asyncio.create_task(lead())
        await asyncio.sleep(0.02)
        follower = await collect(b, producer("B2"))
        t.cancel()
        return follower
    calls.clear()
    out = run(crash())
    assert out[-1]["type"] == "done" and "B2" in calls and b.stats["takeover"] == 1


def test_l3_and_l4_layers_and_metrics(world):  # noqa: F811
    store, llm = MemoryCacheStore(), ScriptLLM(*ANSWER)
    svc = AnswerService(store)
    run(ask(svc, world, llm, "What storage does the Growth plan include?", c=cc(model="m1")))
    # same question under another model: L1/L2 miss, but retrieval (L3) and the query embedding (L4) are reused
    ev, o = run(ask(svc, world, llm, "What storage does the Growth plan include?", c=cc(model="m2"), debug=True))
    d = ev[-1]["debug"]["cache"]
    assert o.layer is None and d["l3"] and d["l4"]
    day = next(k for k in store.hashes if ":metrics:" in k)
    m = run(store.hgetall(day))
    assert m["questions"] == 2 and m["misses"] == 2 and m["l3_hits"] == 1 and m["l4_hits"] == 1 and m["l4_misses"] == 1
    run(ask(svc, world, llm, "What storage does the Growth plan include?", c=cc(model="m2")))
    m = run(store.hgetall(day))
    assert m["hit_l1"] == 1 and m.get("saved_tokens", 0) == 0          # the mock LLM reports no usage here


def test_expiry_and_purge():
    t = [0.0]
    store = MemoryCacheStore(clock=lambda: t[0])
    run(store.set("t:{a}:l1:x", b"v", 10))
    run(store.vec_put("t:{a}:idx:l2", "t:{a}:l2:", "t:{a}:l2:1", [1.0, 0.0], tags={"lang": "en"}, nums={"kb": 1},
                      payload=b"p", ttl_s=10))
    assert run(store.get("t:{a}:l1:x")) == b"v"
    assert run(store.vec_knn("t:{a}:idx:l2", "t:{a}:l2:", [1.0, 0.0], k=1, tags={"lang": "en"}, nums={"kb": 1}))
    assert run(store.vec_knn("t:{a}:idx:l2", "t:{a}:l2:", [1.0, 0.0], k=1, tags={"lang": "bn"}, nums={"kb": 1})) == []
    t[0] = 11.0
    assert run(store.get("t:{a}:l1:x")) is None
    assert run(store.vec_knn("t:{a}:idx:l2", "t:{a}:l2:", [1.0, 0.0], k=1, tags={"lang": "en"}, nums={"kb": 1})) == []
    run(store.set("t:{a}:l1:y", b"v", 10))
    run(store.set("t:{b}:l1:y", b"v", 10))
    assert run(store.purge_prefix("t:{a}:")) >= 1
    assert run(store.get("t:{a}:l1:y")) is None and run(store.get("t:{b}:l1:y")) == b"v"


def test_replayed_payload_is_a_copy():
    store = MemoryCacheStore()
    run(store.set("t:{a}:l1:z", json.dumps({"answer": "x", "sources": []}).encode(), 10))
    p1 = json.loads(run(store.get("t:{a}:l1:z")))
    p1["answer"] = "mutated"
    assert json.loads(run(store.get("t:{a}:l1:z")))["answer"] == "x"


def test_hit_debug_has_the_same_shape_as_a_live_run(world):  # noqa: F811
    store, llm = MemoryCacheStore(), ScriptLLM(*ANSWER)
    svc = AnswerService(store)
    run(ask(svc, world, llm, "How much is the Growth plan?"))
    ev, o = run(ask(svc, world, llm, "How much is the Growth plan?", debug=True))
    d = ev[-1]["debug"]
    assert o.layer == "l1" and d["cache"]["layer"] == "l1" and d["intent"] == "numeric_exact" and d["lang"]["reply"] == "en"
    assert d["timing_ms"]["total"] >= 0


def test_faq_helpers():
    pytest.importorskip("sqlalchemy")
    from onechat.services.faqs import _clean, content_hash, faq_document
    f = _clean({"question_en": " Do you  offer a trial? ", "answer_en": "No.", "aliases": ["trial?", "trial?", ""]})
    assert f["question_en"] == "Do you offer a trial?" and f["aliases"] == ["trial?"] and f["question_bn"] is None
    assert content_hash(f) == content_hash({**f, "question_en": "do you offer a trial"})
    doc = faq_document({**f, "question_bn": "ট্রায়াল আছে?", "answer_bn": "না।"})
    assert doc.source_type == "faq" and [b.kind for b in doc.blocks] == ["heading", "para", "heading", "para"]
    from onechat.core.errors import ValidationFailed
    with pytest.raises(ValidationFailed):
        _clean({"question_en": "Q?"})
