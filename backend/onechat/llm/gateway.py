"""LLM gateway: one streaming call across a fallback chain of candidates.

Rules (Phase 0 §A.6):
  * Candidates are tried in order; one whose circuit breaker is open is skipped.
  * Before the first token, any retryable error or the first-token timeout moves on to the next candidate.
  * After the first token there are no retries: the stream ends with StreamError("truncated").
  * Usage (tokens, ledger cost, latency, time to first token, every attempt) is reported exactly once
    through `on_usage`, also when every candidate failed.
"""
from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass
from typing import Protocol

from .pricing import cost_micros
from .types import AdapterEvent, Candidate, ChatRequest, Finished, ProviderError, StreamError, TextDelta, UsageRecord, UsageReport


class Adapter(Protocol):
    def stream(self, candidate: Candidate, request: ChatRequest) -> AsyncIterator[AdapterEvent]: ...


class CircuitBreaker(Protocol):
    async def is_open(self, model_id: str) -> bool: ...
    async def record_success(self, model_id: str) -> None: ...
    async def record_failure(self, model_id: str) -> None: ...


class InMemoryCircuitBreaker:
    """Opens after `threshold` consecutive failures for `cool_down_s`. Redis-backed version: same API."""

    def __init__(self, threshold: int = 3, cool_down_s: float = 30.0, clock: Callable[[], float] = time.monotonic):
        self.threshold = threshold
        self.cool_down_s = cool_down_s
        self._clock = clock
        self._fails: dict[str, int] = {}
        self._open_until: dict[str, float] = {}

    async def is_open(self, model_id: str) -> bool:
        return self._open_until.get(model_id, 0.0) > self._clock()

    async def record_success(self, model_id: str) -> None:
        self._fails.pop(model_id, None)
        self._open_until.pop(model_id, None)

    async def record_failure(self, model_id: str) -> None:
        n = self._fails.get(model_id, 0) + 1
        self._fails[model_id] = n
        if n >= self.threshold:
            self._open_until[model_id] = self._clock() + self.cool_down_s
            self._fails[model_id] = 0


GatewayEvent = TextDelta | Finished | StreamError
UsageSink = Callable[[UsageRecord], Awaitable[None]]


@dataclass
class _Attempt:
    candidate: Candidate
    started: float


class LLMGateway:
    def __init__(self, adapters: dict[str, Adapter], breaker: CircuitBreaker | None = None,
                 clock: Callable[[], float] = time.perf_counter):
        self._adapters = adapters
        self._breaker = breaker or InMemoryCircuitBreaker()
        self._clock = clock

    def _adapter_for(self, kind: str) -> Adapter:
        family = "anthropic" if kind == "anthropic" else "openai_compat"
        return self._adapters[family]

    async def stream(self, chain: list[Candidate], request: ChatRequest, *, request_id: str, tenant_id: str,
                     on_usage: UsageSink) -> AsyncIterator[GatewayEvent]:
        t0 = self._clock()
        record = UsageRecord(request_id=request_id, tenant_id=tenant_id, model_id=None, provider_id=None, provider_key_id=None)
        try:
            committed = False
            for cand in chain:
                if await self._breaker.is_open(cand.model_id):
                    record.attempts.append({"model_id": cand.model_id, "result": "skipped_open_circuit"})
                    continue
                attempt_start = self._clock()
                agen = self._adapter_for(cand.provider_kind).stream(cand, request).__aiter__()
                pending: list[AdapterEvent] = []
                first_text: TextDelta | None = None
                try:
                    # Wait for the first text (or a clean finish) within the first-token budget.
                    async def first() -> None:  # closure is awaited before the loop advances
                        nonlocal first_text
                        async for ev in agen:  # noqa: B023
                            if isinstance(ev, TextDelta):
                                first_text = ev
                                return
                            pending.append(ev)  # noqa: B023
                            if isinstance(ev, Finished):
                                return
                    await asyncio.wait_for(first(), timeout=cand.first_token_timeout_s)
                except (TimeoutError, ProviderError) as exc:
                    await _aclose(agen)
                    await self._breaker.record_failure(cand.model_id)
                    reason = "timeout" if isinstance(exc, asyncio.TimeoutError) else f"error:{getattr(exc, 'status', None) or 'stream'}"
                    record.attempts.append({"model_id": cand.model_id, "result": reason,
                                            "ms": int((self._clock() - attempt_start) * 1000)})
                    if isinstance(exc, ProviderError) and not exc.retryable:
                        break
                    continue

                # Committed to this candidate.
                committed = True
                record.model_id, record.provider_id, record.provider_key_id = cand.model_id, cand.provider_id, cand.key_id
                usage = UsageReport()
                finish: str | None = None
                for ev in pending:
                    if isinstance(ev, UsageReport):
                        usage = ev
                    elif isinstance(ev, Finished):
                        finish = ev.reason
                if first_text is not None:
                    record.ttft_ms = int((self._clock() - t0) * 1000)
                    yield first_text
                try:
                    async for ev in agen:
                        if isinstance(ev, TextDelta):
                            if record.ttft_ms is None:
                                record.ttft_ms = int((self._clock() - t0) * 1000)
                            yield ev
                        elif isinstance(ev, UsageReport):
                            usage = ev
                        elif isinstance(ev, Finished):
                            finish = ev.reason
                except ProviderError:
                    await self._breaker.record_failure(cand.model_id)
                    record.outcome = "truncated"
                    record.attempts.append({"model_id": cand.model_id, "result": "failed_after_first_token"})
                    _fill_usage(record, usage, cand)
                    yield StreamError("truncated", retryable=False)
                    return
                await self._breaker.record_success(cand.model_id)
                record.attempts.append({"model_id": cand.model_id, "result": "ok",
                                        "ms": int((self._clock() - attempt_start) * 1000)})
                record.finish_reason = finish or "stop"
                _fill_usage(record, usage, cand)
                yield Finished(record.finish_reason)
                return

            if not committed:
                record.outcome = "error"
                yield StreamError("providers_busy", retryable=True)
        finally:
            record.latency_ms = int((self._clock() - t0) * 1000)
            await on_usage(record)


def _fill_usage(record: UsageRecord, usage: UsageReport, cand: Candidate) -> None:
    record.tokens_in, record.tokens_cached_in, record.tokens_out = usage.tokens_in, usage.tokens_cached_in, usage.tokens_out
    record.cost_micros = cost_micros(usage, cand.prices)


async def _aclose(agen) -> None:
    close = getattr(agen, "aclose", None)
    if close is not None:
        try:
            await close()
        except Exception:
            pass
