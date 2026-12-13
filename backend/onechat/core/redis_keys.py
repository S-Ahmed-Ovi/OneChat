"""Every Redis key OneChat writes is built here, so namespacing cannot be forgotten.

Tenant keys: "t:{<tenant uuid>}:<family>:..." (the braces form a Redis Cluster hash tag).
Platform keys: "p:<family>:..." and hold no tenant data.
"""
from __future__ import annotations

import uuid

PERSISTENT_REGISTRY = "keys:persistent"


def _tid(tenant_id: str | uuid.UUID) -> str:
    return str(uuid.UUID(str(tenant_id)))  # validates and canonicalises


def tenant_prefix(tenant_id: str | uuid.UUID) -> str:
    return "t:{" + _tid(tenant_id) + "}:"


def t(tenant_id: str | uuid.UUID, *parts: str) -> str:
    for part in parts:
        if not part or any(c in part for c in "{} \n\r"):
            raise ValueError(f"invalid key part: {part!r}")
    return tenant_prefix(tenant_id) + ":".join(parts)


def p(*parts: str) -> str:
    for part in parts:
        if not part or any(c in part for c in "{} \n\r"):
            raise ValueError(f"invalid key part: {part!r}")
    return "p:" + ":".join(parts)


# --- tenant families used in Phase 1
def versions(tenant_id) -> str:
    return t(tenant_id, "ver")


def persistent_registry(tenant_id) -> str:
    return t(tenant_id, PERSISTENT_REGISTRY)


def rate_limit_tenant_ip(tenant_id, ip_hmac: str) -> str:
    return t(tenant_id, "rl", "ip", ip_hmac)


def rate_limit_widget_key(tenant_id, key_id: str) -> str:
    return t(tenant_id, "rl", "wk", key_id)


def quota(tenant_id, yyyymm: str) -> str:
    return t(tenant_id, "quota", yyyymm)


# --- platform families
def rate_limit_ip(ip_hmac: str) -> str:
    return p("rl", "ip", ip_hmac)


def rate_limit_auth(email_hmac: str) -> str:
    return p("rl", "auth", email_hmac)


def circuit(model_id: str) -> str:
    return p("llm", "cb", model_id)


USAGE_STREAM = "p:usage:stream"
