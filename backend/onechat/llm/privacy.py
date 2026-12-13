"""Provider privacy options applied to every request (Phase 0 §11.2)."""
from __future__ import annotations

from copy import deepcopy
from typing import Any

# Defaults per provider kind, merged under the provider row's request_privacy_options (row wins).
DEFAULT_REQUEST_OPTIONS: dict[str, dict[str, Any]] = {
    "openai": {"store": False},
    "openrouter": {"provider": {"data_collection": "deny", "zdr": True}},
}


class PrivacyPolicyViolation(Exception):
    pass


def deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    out = deepcopy(base)
    for k, v in override.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = deep_merge(out[k], v)
        else:
            out[k] = deepcopy(v)
    return out


def request_options(provider_kind: str, row_options: dict[str, Any] | None) -> dict[str, Any]:
    return deep_merge(DEFAULT_REQUEST_OPTIONS.get(provider_kind, {}), row_options or {})


def check_provider_usable(*, kind: str, trains_on_api_data: str, paid_tier_confirmed: bool) -> None:
    """Refuse configurations the notice promises we avoid."""
    if kind == "gemini" and not paid_tier_confirmed:
        raise PrivacyPolicyViolation("Gemini keys must be from a paid-tier project (free tier may use data for training).")
    if trains_on_api_data == "yes":
        raise PrivacyPolicyViolation("This provider is marked as training on API data; it cannot serve tenants.")
