"""Anthropic Messages wire format: request payload and stream event parsing (pure, no I/O)."""
from __future__ import annotations

from typing import Any

from ..privacy import request_options
from ..types import AdapterEvent, Candidate, ChatRequest, Finished, ProviderError, TextDelta, UsageReport

API_VERSION = "2023-06-01"


def build_payload(candidate: Candidate, request: ChatRequest) -> dict[str, Any]:
    system = "\n\n".join(m.content for m in request.messages if m.role == "system")
    payload: dict[str, Any] = {
        "model": candidate.model_name,
        "max_tokens": request.max_tokens,
        "temperature": request.temperature,
        "stream": True,
        "messages": [{"role": m.role, "content": m.content} for m in request.messages if m.role != "system"],
    }
    if system:
        payload["system"] = system
    for k, v in request_options(candidate.provider_kind, candidate.privacy_options).items():
        payload.setdefault(k, v)
    return payload


class _UsageAcc:
    def __init__(self) -> None:
        self.tokens_in = 0
        self.cached = 0
        self.tokens_out = 0


def parse_event(event: str, data: dict[str, Any], acc: _UsageAcc) -> list[AdapterEvent]:
    out: list[AdapterEvent] = []
    if event == "message_start":
        u = (data.get("message") or {}).get("usage") or {}
        cached = int(u.get("cache_read_input_tokens") or 0)
        created = int(u.get("cache_creation_input_tokens") or 0)
        acc.tokens_in = int(u.get("input_tokens") or 0) + cached + created
        acc.cached = cached
        acc.tokens_out = int(u.get("output_tokens") or 0)
    elif event == "content_block_delta":
        delta = data.get("delta") or {}
        if delta.get("type") == "text_delta" and delta.get("text"):
            out.append(TextDelta(delta["text"]))
    elif event == "message_delta":
        u = data.get("usage") or {}
        if "output_tokens" in u:
            acc.tokens_out = int(u["output_tokens"])
        reason = (data.get("delta") or {}).get("stop_reason")
        if reason:
            out.append(Finished("length" if reason == "max_tokens" else ("stop" if reason == "end_turn" else str(reason))))
    elif event == "message_stop":
        out.append(UsageReport(tokens_in=acc.tokens_in, tokens_cached_in=acc.cached, tokens_out=acc.tokens_out))
    elif event == "error":
        raise ProviderError("provider stream error", retryable=True)
    return out
