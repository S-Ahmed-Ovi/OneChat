"""Unit tests: index mapping/resolver/provisioning (fake client), pricing, privacy, SSE, adapters' parsing, gateway."""
from __future__ import annotations

import asyncio
import json
import uuid

import pytest

from onechat.llm.adapters import anthropic_wire as anth
from onechat.llm.adapters import openai_wire as oai
from onechat.llm.adapters.sse import SseParser
from onechat.llm.gateway import InMemoryCircuitBreaker, LLMGateway
from onechat.llm.pricing import cost_micros
from onechat.llm.privacy import PrivacyPolicyViolation, check_provider_usable, request_options
from onechat.llm.types import (
    Candidate,
    ChatRequest,
    Finished,
    Message,
    Prices,
    ProviderError,
    StreamError,
    TextDelta,
    UsageReport,
)
from onechat.search import provisioning as prov
from onechat.search.mapping import EmbeddingSpec, index_body
from onechat.search.resolver import ShardBudget, TenantIndexResolver, alias_name, index_name

TID = "3f2b8c1e-5d4a-4c3b-9a8e-7f6d5c4b3a21"
EMB = EmbeddingSpec(profile_id="p1", model_name="embed-x", dimension=1024)


# ----------------------------------------------------------------------------- search
def test_names_and_resolver():
    assert alias_name(TID) == "onechat_t_3f2b8c1e5d4a4c3b9a8e7f6d5c4b3a21"
    assert index_name(TID, 2).endswith("_v2")
    r = TenantIndexResolver()
    assert r.target(TID).routing is None
    pooled = r.target(TID, "pooled")
    assert pooled.routing == TID and pooled.filter == {"term": {"tenant_id": TID}}
    with pytest.raises(ValueError):
        index_name(TID, 0)


def test_mapping_records_embedding_and_bangla_analyzers():
    body = index_body(tenant_id=TID, generation=1, embedding=EMB)
    meta = body["mappings"]["_meta"]
    assert meta["embedding_model"] == "embed-x" and meta["embedding_dim"] == 1024 and meta["tenant_id"] == TID
    assert body["mappings"]["properties"]["embedding"]["dimension"] == 1024
    bn = body["settings"]["analysis"]["analyzer"]["oc_bn"]
    assert "bengali_normalization" in bn["filter"] and "decimal_digit" in bn["filter"] and bn["tokenizer"] == "icu_tokenizer"
    assert body["settings"]["index"]["number_of_shards"] == 1
    builtin = index_body(tenant_id=TID, generation=1, embedding=EMB, icu=False)
    assert builtin["settings"]["analysis"]["analyzer"]["oc_bn"]["tokenizer"] == "standard"
    assert "icu_normalizer" not in json.dumps(builtin)


def test_shard_budget():
    b = ShardBudget(heap_gb=1.5)
    assert b.total == 37 and b.usable == 24
    assert b.can_add(23) and not b.can_add(24)


class FakeIndices:
    def __init__(self):
        self.indices: dict[str, dict] = {}
        self.aliases: dict[str, str] = {}

    async def exists(self, index):
        return index in self.indices

    async def create(self, index, body):
        self.indices[index] = body

    async def delete(self, index):
        assert "*" not in index
        self.indices.pop(index)

    async def exists_alias(self, name):
        return name in self.aliases

    async def get_alias(self, name):
        return {self.aliases[name]: {}}

    async def update_aliases(self, body):
        for action in body["actions"]:
            (op, spec), = action.items()
            if op == "add":
                self.aliases[spec["alias"]] = spec["index"]
            elif op == "remove":
                assert self.aliases.get(spec["alias"]) == spec["index"]
                del self.aliases[spec["alias"]]

    async def get_mapping(self, index):
        target = self.aliases.get(index, index)
        return {target: {"mappings": self.indices[target]["mappings"]}}

    async def get(self, index, ignore_unavailable=False):
        prefix = index.rstrip("*")
        return {k: {} for k in self.indices if k.startswith(prefix)}


class FakeCluster:
    def __init__(self, shards=0):
        self.shards = shards

    async def health(self):
        return {"active_shards": self.shards}


class FakeClient:
    def __init__(self, shards=0):
        self.indices = FakeIndices()
        self.cluster = FakeCluster(shards)


def test_provision_is_idempotent_and_swaps_atomically():
    c = FakeClient()

    async def go():
        budget = ShardBudget(heap_gb=4)
        name = await prov.provision_index(c, tenant_id=TID, generation=1, embedding=EMB, budget=budget)
        assert await prov.provision_index(c, tenant_id=TID, generation=1, embedding=EMB, budget=budget) == name
        assert c.indices.aliases[alias_name(TID)] == name
        await prov.assert_embedding_matches(c, tenant_id=TID, embedding=EMB)
        with pytest.raises(prov.EmbeddingMismatch):
            await prov.assert_embedding_matches(c, tenant_id=TID, embedding=EmbeddingSpec("p2", "other", 768))
        await c.indices.create(index=index_name(TID, 2), body=index_body(tenant_id=TID, generation=2, embedding=EMB))
        await prov.swap_alias(c, tenant_id=TID, from_generation=1, to_generation=2)
        assert c.indices.aliases[alias_name(TID)] == index_name(TID, 2)
        other = str(uuid.uuid4())
        await prov.provision_index(c, tenant_id=other, generation=1, embedding=EMB, budget=budget)
        deleted = await prov.delete_tenant_indices(c, tenant_id=TID)
        assert deleted == [index_name(TID, 1), index_name(TID, 2)]
        assert index_name(other, 1) in c.indices.indices
    asyncio.run(go())


def test_provision_refuses_when_shard_budget_is_full():
    c = FakeClient(shards=24)
    with pytest.raises(prov.ShardBudgetExceeded):
        asyncio.run(prov.provision_index(c, tenant_id=TID, generation=1, embedding=EMB, budget=ShardBudget(heap_gb=1.5)))


# ----------------------------------------------------------------------------- pricing & privacy
def test_cost_uses_integer_micros_and_cached_price():
    prices = Prices(input_micros_per_mtok=150_000, output_micros_per_mtok=600_000, cached_input_micros_per_mtok=75_000)
    usage = UsageReport(tokens_in=10_000, tokens_cached_in=4_000, tokens_out=500)
    # 6000*0.15 + 4000*0.075 + 500*0.6 = 900 + 300 + 300 micro-USD
    assert cost_micros(usage, prices) == 1500
    assert cost_micros(usage, None) == 0
    # cached tokens are clamped to tokens_in; with no cached price they cost the normal input price
    assert cost_micros(UsageReport(tokens_in=100, tokens_cached_in=500), Prices(1_000_000, 0)) == 100


def test_privacy_defaults_and_overrides():
    assert request_options("openai", None) == {"store": False}
    assert request_options("openrouter", {"provider": {"order": ["x"]}}) == {
        "provider": {"data_collection": "deny", "zdr": True, "order": ["x"]}}
    assert request_options("groq", None) == {}
    with pytest.raises(PrivacyPolicyViolation):
        check_provider_usable(kind="gemini", trains_on_api_data="no", paid_tier_confirmed=False)
    with pytest.raises(PrivacyPolicyViolation):
        check_provider_usable(kind="openai", trains_on_api_data="yes", paid_tier_confirmed=False)
    check_provider_usable(kind="gemini", trains_on_api_data="no", paid_tier_confirmed=True)


# ----------------------------------------------------------------------------- SSE and adapter parsing
def test_sse_parser_handles_split_chunks():
    p = SseParser()
    out = list(p.feed("event: content_block_delta\ndata: {\"a\":"))
    assert out == []
    out = list(p.feed("1}\n\n: comment\ndata: x\r\n\r\n"))
    assert [(e.event, e.data) for e in out] == [("content_block_delta", '{"a":1}'), ("message", "x")]


def cand(kind="openai", model="m1", **kw):
    return Candidate(model_id=model, provider_id="p-" + model, provider_kind=kind, base_url="https://x.test/v1",
                     model_name=model, key_id="k-" + model, api_key="sk-test-1234", **kw)


def test_openai_payload_merges_privacy_and_parses_usage():
    req = ChatRequest(messages=(Message("system", "S"), Message("user", "U")), max_tokens=50)
    payload = oai.build_payload(cand("openai"), req)
    assert payload["store"] is False and payload["stream_options"] == {"include_usage": True}
    assert oai.build_payload(cand("openrouter"), req)["provider"]["zdr"] is True
    assert "store" not in oai.build_payload(cand("groq"), req)
    events = oai.parse_chunk({"choices": [{"delta": {"content": "Hi"}, "finish_reason": None}]})
    assert events == [TextDelta("Hi")]
    events = oai.parse_chunk({"choices": [], "usage": {"prompt_tokens": 10, "completion_tokens": 3,
                                                       "prompt_tokens_details": {"cached_tokens": 4}}})
    assert events == [UsageReport(10, 4, 3)]


def test_anthropic_payload_and_event_parsing():
    req = ChatRequest(messages=(Message("system", "Rules"), Message("user", "Q")), max_tokens=20)
    payload = anth.build_payload(cand("anthropic"), req)
    assert payload["system"] == "Rules" and payload["messages"] == [{"role": "user", "content": "Q"}]
    acc = anth._UsageAcc()
    assert anth.parse_event("message_start", {"message": {"usage": {"input_tokens": 7, "cache_read_input_tokens": 3}}}, acc) == []
    assert anth.parse_event("content_block_delta", {"delta": {"type": "text_delta", "text": "Yo"}}, acc) == [TextDelta("Yo")]
    assert anth.parse_event("message_delta", {"delta": {"stop_reason": "max_tokens"}, "usage": {"output_tokens": 5}}, acc) == [Finished("length")]
    assert anth.parse_event("message_stop", {}, acc) == [UsageReport(10, 3, 5)]
    with pytest.raises(ProviderError):
        anth.parse_event("error", {"error": {}}, acc)


# ----------------------------------------------------------------------------- gateway
class ScriptAdapter:
    """Fake adapter: per model, a script of ('text', s) | ('usage', in, out) | ('finish', r) | ('error',) | ('sleep', s)."""

    def __init__(self, scripts: dict[str, list[tuple]]):
        self.scripts = scripts
        self.calls: list[str] = []

    async def stream(self, candidate, request):
        self.calls.append(candidate.model_id)
        for step in self.scripts[candidate.model_id]:
            kind = step[0]
            if kind == "sleep":
                await asyncio.sleep(step[1])
            elif kind == "text":
                yield TextDelta(step[1])
            elif kind == "usage":
                yield UsageReport(tokens_in=step[1], tokens_out=step[2])
            elif kind == "finish":
                yield Finished(step[1])
            elif kind == "error":
                raise ProviderError("boom", status=503, retryable=True)
            elif kind == "fatal":
                raise ProviderError("bad request", status=400, retryable=False)


def run_gateway(adapter, chain, breaker=None):
    gw = LLMGateway({"openai_compat": adapter, "anthropic": adapter}, breaker=breaker)
    records = []

    async def sink(r):
        records.append(r)

    async def go():
        out = []
        async for ev in gw.stream(chain, ChatRequest(messages=(Message("user", "q"),)), request_id="r1", tenant_id=TID, on_usage=sink):
            out.append(ev)
        return out
    return asyncio.run(go()), records


PRICES = Prices(input_micros_per_mtok=1_000_000, output_micros_per_mtok=2_000_000)


def test_gateway_happy_path_reports_usage_once():
    adapter = ScriptAdapter({"a": [("text", "Hel"), ("text", "lo"), ("finish", "stop"), ("usage", 100, 2)]})
    events, records = run_gateway(adapter, [cand(model="a", prices=PRICES)])
    assert [e.text for e in events if isinstance(e, TextDelta)] == ["Hel", "lo"]
    assert isinstance(events[-1], Finished) and events[-1].reason == "stop"
    (r,) = records
    assert (r.model_id, r.tokens_in, r.tokens_out, r.cost_micros, r.outcome) == ("a", 100, 2, 104, "answer")
    assert r.ttft_ms is not None and r.ttft_ms <= r.latency_ms


def test_gateway_falls_back_before_first_token():
    adapter = ScriptAdapter({"a": [("error",)], "b": [("text", "ok"), ("finish", "stop")]})
    events, records = run_gateway(adapter, [cand(model="a"), cand(model="b", kind="anthropic")])
    assert adapter.calls == ["a", "b"]
    assert [e.text for e in events if isinstance(e, TextDelta)] == ["ok"]
    assert records[0].model_id == "b"
    assert [a["result"] for a in records[0].attempts] == ["error:503", "ok"]


def test_gateway_first_token_timeout_moves_on():
    adapter = ScriptAdapter({"slow": [("sleep", 0.5), ("text", "late")], "fast": [("text", "on time"), ("finish", "stop")]})
    events, records = run_gateway(adapter, [cand(model="slow", first_token_timeout_s=0.05), cand(model="fast")])
    assert [e.text for e in events if isinstance(e, TextDelta)] == ["on time"]
    assert records[0].attempts[0]["result"] == "timeout"


def test_gateway_never_retries_after_first_token():
    adapter = ScriptAdapter({"a": [("text", "partial"), ("error",)], "b": [("text", "should not run")]})
    events, records = run_gateway(adapter, [cand(model="a"), cand(model="b")])
    assert adapter.calls == ["a"]
    assert isinstance(events[-1], StreamError) and events[-1].code == "truncated"
    assert records[0].outcome == "truncated"


def test_gateway_all_failed_and_non_retryable_stop():
    adapter = ScriptAdapter({"a": [("error",)], "b": [("error",)]})
    events, records = run_gateway(adapter, [cand(model="a"), cand(model="b")])
    assert isinstance(events[-1], StreamError) and events[-1].code == "providers_busy"
    assert records[0].outcome == "error" and records[0].model_id is None and len(records) == 1
    adapter = ScriptAdapter({"a": [("fatal",)], "b": [("text", "x")]})
    events, _ = run_gateway(adapter, [cand(model="a"), cand(model="b")])
    assert adapter.calls == ["a"] and events[-1].code == "providers_busy"


def test_circuit_breaker_skips_failing_model():
    now = [0.0]
    breaker = InMemoryCircuitBreaker(threshold=2, cool_down_s=10, clock=lambda: now[0])
    adapter = ScriptAdapter({"a": [("error",)], "b": [("text", "ok"), ("finish", "stop")]})
    for _ in range(2):
        run_gateway(adapter, [cand(model="a"), cand(model="b")], breaker)
    adapter.calls.clear()
    _, records = run_gateway(adapter, [cand(model="a"), cand(model="b")], breaker)
    assert adapter.calls == ["b"] and records[0].attempts[0]["result"] == "skipped_open_circuit"
    now[0] = 11
    adapter.calls.clear()
    run_gateway(adapter, [cand(model="a"), cand(model="b")], breaker)
    assert adapter.calls == ["a", "b"]
