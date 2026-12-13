"""Anthropic Messages API streaming adapter."""
from __future__ import annotations

import json
from collections.abc import AsyncIterator

import httpx

from ..types import AdapterEvent, Candidate, ChatRequest, Message, ProviderError
from .anthropic_wire import API_VERSION, _UsageAcc, build_payload, parse_event
from .openai_wire import RETRYABLE_STATUS
from .sse import SseParser


class AnthropicAdapter:
    def __init__(self, client: httpx.AsyncClient):
        self._client = client

    async def stream(self, candidate: Candidate, request: ChatRequest) -> AsyncIterator[AdapterEvent]:
        url = candidate.base_url.rstrip("/") + "/v1/messages"
        headers = {"x-api-key": candidate.api_key, "anthropic-version": API_VERSION, "content-type": "application/json"}
        timeout = httpx.Timeout(candidate.total_timeout_s, connect=candidate.connect_timeout_s)
        acc = _UsageAcc()
        try:
            async with self._client.stream("POST", url, headers=headers, json=build_payload(candidate, request), timeout=timeout) as resp:
                if resp.status_code >= 400:
                    await resp.aread()
                    raise ProviderError(f"HTTP {resp.status_code}", status=resp.status_code,
                                        retryable=resp.status_code in RETRYABLE_STATUS or resp.status_code in (401, 403))
                parser = SseParser()
                async for chunk in resp.aiter_text():
                    for ev in parser.feed(chunk):
                        try:
                            data = json.loads(ev.data)
                        except json.JSONDecodeError:
                            continue
                        for out in parse_event(ev.event, data, acc):
                            yield out
        except httpx.TimeoutException as exc:
            raise ProviderError("timeout", retryable=True) from exc
        except httpx.TransportError as exc:
            raise ProviderError("transport error", retryable=True) from exc

    async def test_key(self, candidate: Candidate) -> None:
        req = ChatRequest(messages=(Message("user", "Reply with OK."),), max_tokens=3, temperature=0)
        async for _ in self.stream(candidate, req):
            pass
