"""OpenAI-compatible wire format: request payload and stream chunk parsing (pure, no I/O)."""
from __future__ import annotations

from typing import Any

from ..privacy import request_options
from ..types import AdapterEvent, Candidate, ChatRequest, Finished, TextDelta, UsageReport

RETRYABLE_STATUS = {408, 409, 425, 429, 500, 502, 503, 504, 529}


def build_payload(candidate: Candidate, request: ChatRequest) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "model": candidate.model_name,
        "messages": [{"role": m.role, "content": m.content} for m in request.messages],
        "max_tokens": request.max_tokens,
        "temperature": request.temperature,
        "stream": True,
        "stream_options": {"include_usage": True},
    }
    extra = request_options(candidate.provider_kind, candidate.privacy_options)
    for k, v in extra.items():
        payload.setdefault(k, v)
    return payload


def parse_chunk(data: dict[str, Any]) -> list[AdapterEvent]:
    events: list[AdapterEvent] = []
    for choice in data.get("choices") or []:
        delta = choice.get("delta") or {}
        text = delta.get("content")
        if text:
            events.append(TextDelta(text))
        if choice.get("finish_reason"):
            events.append(Finished(str(choice["finish_reason"])))
    usage = data.get("usage")
    if usage:
        details = usage.get("prompt_tokens_details") or {}
        events.append(UsageReport(
            tokens_in=int(usage.get("prompt_tokens") or 0),
            tokens_cached_in=int(details.get("cached_tokens") or 0),
            tokens_out=int(usage.get("completion_tokens") or 0),
        ))
    return events
