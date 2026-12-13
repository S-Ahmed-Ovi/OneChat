"""TenantIndexResolver: the only place that knows how a tenant maps to OpenSearch indices.

Dedicated tier (v1): alias  onechat_t_<tid32>  ->  index  onechat_t_<tid32>_v<generation>.
Pooled tier (exit strategy, Phase 0 §7.3): the same alias points at a shared index with alias-level
filter + routing; callers receive routing and filter here and never need to know which tier is used.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Any

PREFIX = "onechat_t_"
POOL_PREFIX = "onechat_pool_"


@dataclass(frozen=True)
class SearchTarget:
    alias: str
    routing: str | None = None
    filter: dict[str, Any] | None = field(default=None)


def tid32(tenant_id: str | uuid.UUID) -> str:
    return uuid.UUID(str(tenant_id)).hex


def alias_name(tenant_id: str | uuid.UUID) -> str:
    return f"{PREFIX}{tid32(tenant_id)}"


def index_name(tenant_id: str | uuid.UUID, generation: int) -> str:
    if generation < 1:
        raise ValueError("generation starts at 1")
    return f"{alias_name(tenant_id)}_v{generation}"


def index_pattern(tenant_id: str | uuid.UUID) -> str:
    return f"{alias_name(tenant_id)}_v*"


class TenantIndexResolver:
    def target(self, tenant_id: str | uuid.UUID, tier: str = "dedicated") -> SearchTarget:
        alias = alias_name(tenant_id)
        if tier == "dedicated":
            return SearchTarget(alias=alias)
        if tier == "pooled":
            tid = str(uuid.UUID(str(tenant_id)))
            return SearchTarget(alias=alias, routing=tid, filter={"term": {"tenant_id": tid}})
        raise ValueError(f"unknown tier {tier!r}")


@dataclass(frozen=True)
class ShardBudget:
    heap_gb: float
    shards_per_gb: int = 25
    headroom: float = 0.30
    spare_for_reindex: int = 1

    @property
    def total(self) -> int:
        return int(self.heap_gb * self.shards_per_gb)

    @property
    def usable(self) -> int:
        return max(0, int(self.total * (1 - self.headroom)) - self.spare_for_reindex)

    def can_add(self, current_shards: int, new_shards: int = 1) -> bool:
        return current_shards + new_shards <= self.usable
