"""OpenAI-compatible Chat Completions streaming adapter.

Covers OpenAI, Groq, OpenRouter, Gemini's OpenAI-compatible endpoint and self-hosted servers (vLLM, Ollama, ...).
"""
from __future__ import annotations

import json
from collections.abc import AsyncIterator

import httpx

from ..types import AdapterEvent, Candidate, ChatRequest, ProviderError
from .openai_wire import RETRYABLE_STATUS, build_payload, parse_chunk
from .sse import SseParser


class OpenAICompatAdapter:
    def __init__(self, client: httpx.AsyncClient):
        self._client = client

    async def stream(self, candidate: Candidate, request: ChatRequest) -> AsyncIterator[AdapterEvent]:
        url = candidate.base_url.rstrip("/") + "/chat/completions"
        headers = {"Authorization": f"Bearer {candidate.api_key}", "Content-Type": "application/json"}
        timeout = httpx.Timeout(candidate.total_timeout_s, connect=candidate.connect_timeout_s)
        try:
            async with self._client.stream("POST", url, headers=headers, json=build_payload(candidate, request), timeout=timeout) as resp:
                if resp.status_code >= 400:
                    await resp.aread()
                    raise ProviderError(f"HTTP {resp.status_code}", status=resp.status_code,
                                        retryable=resp.status_code in RETRYABLE_STATUS or resp.status_code in (401, 403))
                parser = SseParser()
                async for chunk in resp.aiter_text():
                    for ev in parser.feed(chunk):
                        if ev.data.strip() == "[DONE]":
                            return
                        try:
                            data = json.loads(ev.data)
                        except json.JSONDecodeError:
                            continue
                        if "error" in data:
                            raise ProviderError("provider stream error", retryable=True)
                        for out in parse_chunk(data):
                            yield out
        except httpx.TimeoutException as exc:
            raise ProviderError("timeout", retryable=True) from exc
        except httpx.TransportError as exc:
            raise ProviderError("transport error", retryable=True) from exc

    async def test_key(self, candidate: Candidate) -> None:
        """Smallest possible call, used by the admin 'Test connection' button."""
        from ..types import Message
        req = ChatRequest(messages=(Message("user", "Reply with OK."),), max_tokens=3, temperature=0)
        async for _ in self.stream(candidate, req):
            pass
