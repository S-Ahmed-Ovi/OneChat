"""Create / swap / delete tenant indices. Written against a minimal client protocol so the logic is
tested with a fake client; production passes opensearchpy.AsyncOpenSearch."""
from __future__ import annotations

from typing import Any, Protocol

from .mapping import EmbeddingSpec, index_body
from .resolver import ShardBudget, alias_name, index_name, index_pattern


class IndicesClient(Protocol):
    async def exists(self, index: str) -> bool: ...
    async def create(self, index: str, body: dict[str, Any]) -> Any: ...
    async def delete(self, index: str) -> Any: ...
    async def exists_alias(self, name: str) -> bool: ...
    async def get_alias(self, name: str) -> dict[str, Any]: ...
    async def update_aliases(self, body: dict[str, Any]) -> Any: ...
    async def get_mapping(self, index: str) -> dict[str, Any]: ...
    async def get(self, index: str, ignore_unavailable: bool = ...) -> dict[str, Any]: ...


class ClusterClient(Protocol):
    async def health(self) -> dict[str, Any]: ...


class SearchClient(Protocol):
    indices: IndicesClient
    cluster: ClusterClient


class ShardBudgetExceeded(Exception):
    pass


class EmbeddingMismatch(Exception):
    pass


async def current_shard_count(client: SearchClient) -> int:
    health = await client.cluster.health()
    return int(health.get("active_shards", 0)) + int(health.get("initializing_shards", 0)) + int(health.get("unassigned_shards", 0))


async def provision_index(client: SearchClient, *, tenant_id: str, generation: int, embedding: EmbeddingSpec,
                          budget: ShardBudget, replicas: int = 0, icu: bool = True) -> str:
    """Idempotent: creates the generation index and points the alias at it (write index)."""
    index = index_name(tenant_id, generation)
    alias = alias_name(tenant_id)
    if not await client.indices.exists(index=index):
        if not budget.can_add(await current_shard_count(client), 1 + replicas):
            raise ShardBudgetExceeded(
                f"Shard budget reached ({budget.usable} usable shards). Add memory to OpenSearch or enable the pooled tier."
            )
        await client.indices.create(index=index, body=index_body(
            tenant_id=str(tenant_id), generation=generation, embedding=embedding, replicas=replicas, icu=icu))
    if not await client.indices.exists_alias(name=alias):
        await client.indices.update_aliases(body={"actions": [
            {"add": {"index": index, "alias": alias, "is_write_index": True}}]})
    return index


async def swap_alias(client: SearchClient, *, tenant_id: str, from_generation: int, to_generation: int) -> None:
    """Atomic blue/green switch."""
    alias = alias_name(tenant_id)
    await client.indices.update_aliases(body={"actions": [
        {"remove": {"index": index_name(tenant_id, from_generation), "alias": alias}},
        {"add": {"index": index_name(tenant_id, to_generation), "alias": alias, "is_write_index": True}},
    ]})


async def read_meta(client: SearchClient, *, tenant_id: str) -> dict[str, Any]:
    mapping = await client.indices.get_mapping(index=alias_name(tenant_id))
    first = next(iter(mapping.values()))
    return first["mappings"].get("_meta", {})


async def assert_embedding_matches(client: SearchClient, *, tenant_id: str, embedding: EmbeddingSpec) -> None:
    meta = await read_meta(client, tenant_id=tenant_id)
    if meta.get("embedding_model") != embedding.model_name or int(meta.get("embedding_dim", -1)) != embedding.dimension:
        raise EmbeddingMismatch(
            f"index built with {meta.get('embedding_model')}/{meta.get('embedding_dim')}, "
            f"tenant profile is {embedding.model_name}/{embedding.dimension}; a re-index is required"
        )


async def delete_tenant_indices(client: SearchClient, *, tenant_id: str) -> list[str]:
    """Delete every generation of the tenant's index by explicit name (wildcard deletes may be disabled)."""
    found = await client.indices.get(index=index_pattern(tenant_id), ignore_unavailable=True)
    names = sorted(n for n in found if n.startswith(alias_name(tenant_id) + "_v"))
    for name in names:
        await client.indices.delete(index=name)
    return names
