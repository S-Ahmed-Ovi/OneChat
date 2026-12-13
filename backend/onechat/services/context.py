"""Process-wide dependencies, built once in the API lifespan or the worker, injected everywhere else."""
from __future__ import annotations

import base64
import hashlib
import hmac
from dataclasses import dataclass, field
from typing import Any

from ..core.config import Settings
from ..core.crypto import KeyProvider, LocalKeyProvider
from ..core.ratelimit import RateLimiter
from ..core.tokens import TokenService
from ..db.engine import Database
from ..search.resolver import ShardBudget, TenantIndexResolver
from ..storage.service import LocalBackend, StorageService


@dataclass
class AppContext:
    settings: Settings
    db: Database
    redis: Any                       # redis.asyncio.Redis (core family)
    redis_cache: Any                 # redis.asyncio.Redis, binary (cache family; same instance in v1)
    search: Any                      # opensearchpy.AsyncOpenSearch (or a fake in tests)
    storage: StorageService
    tokens: TokenService
    keys: KeyProvider
    fingerprint_pepper: bytes
    url_key: bytes
    ip_key: bytes
    limiter: RateLimiter
    http: Any                        # httpx.AsyncClient shared by LLM adapters and balance polling
    gateway: Any                     # onechat.llm.gateway.LLMGateway
    resolver: TenantIndexResolver = field(default_factory=TenantIndexResolver)
    enqueue: Any = None              # callable(task_name, **kwargs) -> None; set by API/worker setup
    background: list = field(default_factory=list)   # in-process tasks when ONECHAT_TASKS_EAGER=true
    cache_store: Any = None          # onechat.cache.store.CacheStore; Redis unless a test sets the in-memory one

    @property
    def cache(self):
        if self.cache_store is None:
            from ..cache.store import RedisCacheStore
            self.cache_store = RedisCacheStore(self.redis_cache)
        return self.cache_store

    @property
    def shard_budget(self) -> ShardBudget:
        s = self.settings
        return ShardBudget(heap_gb=s.opensearch_heap_gb, shards_per_gb=s.opensearch_shards_per_gb_heap,
                           headroom=s.opensearch_budget_headroom)

    def ip_hash(self, ip: str | None) -> str:
        return hmac.new(self.ip_key, (ip or "unknown").encode(), hashlib.sha256).hexdigest()[:24]

    def email_hash(self, email: str) -> str:
        return hmac.new(self.ip_key, email.strip().lower().encode(), hashlib.sha256).hexdigest()[:24]


def _b64key(value: str, name: str) -> bytes:
    raw = base64.b64decode(value) if value else b""
    if len(raw) < 32:
        raise RuntimeError(f"ONECHAT_{name.upper()} must be base64 of at least 32 bytes")
    return raw


async def build_context(settings: Settings) -> AppContext:
    """Create real clients. Imported lazily so pure modules stay importable without these packages."""
    import httpx
    import redis.asyncio as aioredis
    from opensearchpy import AsyncOpenSearch

    from ..llm.adapters.anthropic import AnthropicAdapter
    from ..llm.adapters.openai_compat import OpenAICompatAdapter
    from ..llm.breaker import RedisCircuitBreaker
    from ..llm.gateway import LLMGateway

    settings.require_secrets()
    db = Database(app_url=settings.db_app_url, platform_url=settings.db_platform_url,
                  gateway_url=settings.db_gateway_url, pool_size=settings.db_pool_size)
    redis = aioredis.from_url(settings.redis_core_url, decode_responses=True)
    # The cache family is binary (vectors, packed payloads), so it always gets its own non-decoding client,
    # even when both URLs point at the same Redis instance.
    redis_cache = aioredis.from_url(settings.redis_cache_url, decode_responses=False)
    auth = (settings.opensearch_user, settings.opensearch_password) if settings.opensearch_user else None
    search = AsyncOpenSearch(hosts=[settings.opensearch_url], http_auth=auth, verify_certs=settings.opensearch_verify_certs,
                             ssl_show_warn=False, timeout=10, max_retries=1, retry_on_timeout=False)
    http = httpx.AsyncClient(limits=httpx.Limits(max_connections=100, max_keepalive_connections=20),
                             headers={"User-Agent": "OneChat/0.1"})
    gateway = LLMGateway({"openai_compat": OpenAICompatAdapter(http), "anthropic": AnthropicAdapter(http)},
                         breaker=RedisCircuitBreaker(redis))
    return AppContext(
        settings=settings, db=db, redis=redis, redis_cache=redis_cache, search=search,
        storage=StorageService(LocalBackend(settings.files_root), _b64key(settings.url_signing_key, "url_signing_key")),
        tokens=TokenService.from_env_value(settings.jwt_signing_keys, access_ttl_s=settings.access_token_ttl_s,
                                           widget_ttl_s=settings.widget_token_ttl_s),
        keys=LocalKeyProvider.from_env_value(settings.keks),
        fingerprint_pepper=_b64key(settings.key_fingerprint_pepper, "key_fingerprint_pepper"),
        url_key=_b64key(settings.url_signing_key, "url_signing_key"),
        ip_key=_b64key(settings.ip_hash_key, "ip_hash_key"),
        limiter=RateLimiter(redis), http=http, gateway=gateway,
    )


async def close_context(ctx: AppContext) -> None:
    await ctx.db.dispose()
    await ctx.http.aclose()
    await ctx.search.close()
    await ctx.redis.aclose()
    if ctx.redis_cache is not ctx.redis:
        await ctx.redis_cache.aclose()

