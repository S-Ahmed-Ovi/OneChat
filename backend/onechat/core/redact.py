"""What workspace users may see about the AI behind their assistant.

Policy: workspace owners and viewers never see which model answers (LLM, embedding or reranker), token counts,
token prices or model cost. Platform admins see all of it on the platform screens. Everything returned by a
workspace-scoped route that could carry such data passes through `for_tenant()`; it is a recursive deny-list,
so new debug fields that reuse these names are hidden by default.
"""
from __future__ import annotations

from typing import Any

HIDDEN_KEYS = frozenset({
    # which model / provider
    "model", "model_id", "model_name", "models", "model_ids", "embedding_model", "embed_model", "profile_model",
    "reranker_model",
    # tokens
    "tokens", "tokens_in", "tokens_out", "tokens_cached_in", "saved_tokens", "prompt_tokens", "completion_tokens",
    "context_tokens", "budget_tokens",
    # money for model use
    "cost", "cost_micros", "cost_usd", "cost_usd_est", "saved_cost_micros", "saved_cost_usd", "price", "prices",
    "input_micros_per_mtok", "output_micros_per_mtok", "cached_input_micros_per_mtok",
})


def _reranker_kind(value: Any) -> Any:
    # "hosted:wire:model-name" / "onnx:model-dir" → "hosted" / "onnx"; "lexical" stays.
    return value.split(":", 1)[0] if isinstance(value, str) else value


def for_tenant(obj: Any) -> Any:
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            if k in HIDDEN_KEYS:
                continue
            out[k] = _reranker_kind(v) if k == "reranker" else for_tenant(v)
        return out
    if isinstance(obj, (list, tuple)):
        return [for_tenant(v) for v in obj]
    return obj
