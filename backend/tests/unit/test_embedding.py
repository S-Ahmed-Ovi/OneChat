from __future__ import annotations

import asyncio
import json
import math

import pytest

from onechat.rag.embedding import EmbeddingError, HashingEmbedder, OpenAICompatEmbedder, TEIEmbedder, suggested_prefixes


class Resp:
    def __init__(self, status, payload):
        self.status_code, self._p = status, payload
        self.text = json.dumps(payload)

    def json(self):
        return self._p


class FakeHttp:
    def __init__(self, responder):
        self.calls, self.responder = [], responder

    async def post(self, url, json=None, timeout=None, headers=None):
        self.calls.append({"url": url, "json": json, "headers": headers or {}})
        return self.responder(url, json)


def run(c):
    return asyncio.run(c)


def test_openai_compat_prefixes_batching_normalisation_and_dimensions():
    def responder(url, body):
        data = [{"index": i, "embedding": [3.0, 4.0]} for i in range(len(body["input"]))][::-1]
        return Resp(200, {"data": data, "usage": {"prompt_tokens": 7}})
    http = FakeHttp(responder)
    e = OpenAICompatEmbedder(http, base_url="https://api.example.test/v1/", api_key="sk-x", model_name="text-embedding-3-large",
                             dimension=2, query_prefix="q: ", passage_prefix="p: ")
    e.batch_size = 2
    res = run(e.embed(["a", "b", "c"], kind="passage"))
    assert len(http.calls) == 2 and res.tokens == 14
    assert http.calls[0]["url"] == "https://api.example.test/v1/embeddings"
    assert http.calls[0]["json"]["input"] == ["p: a", "p: b"] and http.calls[0]["json"]["dimensions"] == 2
    assert http.calls[0]["headers"]["Authorization"] == "Bearer sk-x"
    assert all(math.isclose(sum(x * x for x in v), 1.0) for v in res.vectors)
    run(e.embed(["x"], kind="query"))
    assert http.calls[-1]["json"]["input"] == ["q: x"]


def test_dimension_mismatch_and_http_errors_are_safe():
    e = OpenAICompatEmbedder(FakeHttp(lambda u, b: Resp(200, {"data": [{"index": 0, "embedding": [1.0] * 3}]})),
                             base_url="https://x.test", api_key="sk-secret", model_name="m", dimension=2)
    with pytest.raises(EmbeddingError, match="3 dimensions"):
        run(e.embed(["a"], kind="query"))
    e2 = OpenAICompatEmbedder(FakeHttp(lambda u, b: Resp(401, {"error": "bad key sk-secret"})),
                              base_url="https://x.test", api_key="sk-secret", model_name="m", dimension=2)
    with pytest.raises(EmbeddingError) as info:
        run(e2.embed(["a"], kind="query"))
    assert "sk-secret" not in str(info.value) and "401" in str(info.value)


def test_tei_never_truncates_silently():
    http = FakeHttp(lambda u, b: Resp(413, {"error": "Input validation error: inputs must have less than 8192 tokens"}))
    e = TEIEmbedder(http, base_url="http://embed", model_name="BAAI/bge-m3", dimension=1024)
    with pytest.raises(EmbeddingError, match="longer than the embedding model"):
        run(e.embed(["x" * 100], kind="passage"))
    assert http.calls[0]["json"]["truncate"] is False and http.calls[0]["url"] == "http://embed/embed"


def test_hashing_embedder_is_deterministic_and_similarity_is_meaningful():
    e = HashingEmbedder(256)
    a, b, c = run(e.embed(["refund policy for annual plans", "annual plan refund policy", "data centre in Singapore"],
                          kind="passage")).vectors
    dot = lambda x, y: sum(i * j for i, j in zip(x, y, strict=True))  # noqa: E731
    assert dot(a, b) > dot(a, c)
    assert run(e.embed(["refund policy for annual plans"], kind="passage")).vectors[0] == a


@pytest.mark.parametrize("model,expected", [
    ("intfloat/multilingual-e5-large", ("query: ", "passage: ")), ("BAAI/bge-m3", ("", "")), ("unknown", ("", ""))])
def test_suggested_prefixes(model, expected):
    assert suggested_prefixes(model) == expected
