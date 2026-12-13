"""Provider-neutral types for the LLM gateway."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal


@dataclass(frozen=True)
class Prices:
    input_micros_per_mtok: int
    output_micros_per_mtok: int
    cached_input_micros_per_mtok: int | None = None


@dataclass(frozen=True)
class Candidate:
    """One model in a tenant's chain, with everything needed to call it. The api_key lives only in memory."""
    model_id: str
    provider_id: str
    provider_kind: str          # openai | anthropic | groq | gemini | openrouter | openai_compatible
    base_url: str
    model_name: str
    key_id: str
    api_key: str = field(repr=False)
    prices: Prices | None = None
    connect_timeout_s: float = 2.0
    first_token_timeout_s: float = 4.0
    total_timeout_s: float = 30.0
    privacy_options: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Message:
    role: Literal["system", "user", "assistant"]
    content: str


@dataclass(frozen=True)
class ChatRequest:
    messages: tuple[Message, ...]
    max_tokens: int = 700
    temperature: float = 0.1


# ---- adapter events
@dataclass(frozen=True)
class TextDelta:
    text: str


@dataclass(frozen=True)
class UsageReport:
    tokens_in: int = 0
    tokens_cached_in: int = 0
    tokens_out: int = 0


@dataclass(frozen=True)
class Finished:
    reason: str   # stop | length | content_filter | error | ...


AdapterEvent = TextDelta | UsageReport | Finished


# ---- gateway output
@dataclass(frozen=True)
class StreamError:
    code: str      # providers_busy | truncated
    retryable: bool


@dataclass
class UsageRecord:
    request_id: str
    tenant_id: str
    model_id: str | None
    provider_id: str | None
    provider_key_id: str | None
    tokens_in: int = 0
    tokens_cached_in: int = 0
    tokens_out: int = 0
    cost_micros: int = 0
    latency_ms: int = 0
    ttft_ms: int | None = None
    finish_reason: str | None = None
    outcome: str = "answer"         # answer | truncated | error
    attempts: list[dict[str, Any]] = field(default_factory=list)


class ProviderError(Exception):
    """Raised by adapters. `retryable` errors move on to the next candidate (only before the first token)."""

    def __init__(self, message: str, *, status: int | None = None, retryable: bool = True):
        super().__init__(message)
        self.status = status
        self.retryable = retryable
