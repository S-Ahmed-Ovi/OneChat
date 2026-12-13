"""Runtime configuration from environment variables (prefix ONECHAT_). Tenant-level settings live in Postgres."""
from __future__ import annotations

from functools import lru_cache

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="ONECHAT_", env_file=".env", extra="ignore")

    env: str = Field(default="development", pattern="^(development|test|production)$")
    public_base_url: str = "http://localhost:8080"          # where the console and API are served
    console_origins: str = "http://localhost:8080,http://localhost:5173"

    # Postgres: one DSN per role (asyncpg). Migrations use the owner DSN.
    db_owner_url: str = "postgresql+asyncpg://onechat_owner:owner@localhost:5432/onechat"
    db_app_url: str = "postgresql+asyncpg://onechat_app:app@localhost:5432/onechat"
    db_platform_url: str = "postgresql+asyncpg://onechat_platform:platform@localhost:5432/onechat"
    db_gateway_url: str = "postgresql+asyncpg://onechat_gateway:gateway@localhost:5432/onechat"
    db_pool_size: int = 10

    # Redis: two logical families; same instance in v1 (see Phase 0 §1.3)
    redis_core_url: str = "redis://localhost:6379/0"
    redis_cache_url: str = "redis://localhost:6379/0"

    # OpenSearch
    opensearch_url: str = "http://localhost:9200"
    opensearch_user: str = ""
    opensearch_password: str = ""
    opensearch_verify_certs: bool = False
    opensearch_heap_gb: float = 1.5                     # used for the shard budget
    opensearch_shards_per_gb_heap: int = 25
    opensearch_budget_headroom: float = 0.30

    # Files
    files_root: str = "/data/files"
    public_assets_root: str = "/data/public"
    widget_ip_rpm: int = 20                 # widget questions per minute per visitor IP (raise only for load tests)
    metrics_token: str = ""                 # optional bearer token for /metrics (it is not routed publicly either way)
    demo_widget_key: str = ""               # optional oc_pk_… key shown as the live demo on the landing page

    # Secrets
    keks: str = ""                    # "local-1:<base64 32 bytes>,..." first = active
    key_fingerprint_pepper: str = ""  # base64, 32 bytes
    jwt_signing_keys: str = ""        # "k1:<base64 PEM>,..." first = active
    url_signing_key: str = ""         # base64, 32 bytes (signed download URLs)
    ip_hash_key: str = ""             # base64, 32 bytes (rate-limit keys never store raw IPs)

    access_token_ttl_s: int = 900
    refresh_token_ttl_days: int = 30
    widget_token_ttl_s: int = 900

    # Email

    # Celery
    celery_broker_url: str = "redis://localhost:6379/1"
    tasks_eager: bool = False         # run tasks inline (tests and single-process dev)

    # Retrieval (Phase 2). Reranker backends are chosen per plan (plans.reranker_mode); these say where they live.
    rerank_timeout_ms: int = 900
    rerank_url: str = ""              # hosted: provider rerank endpoint, or the self-hosted TEI reranker /rerank
    rerank_wire: str = "cohere"       # cohere (Cohere/Jina style) | tei
    rerank_model: str = ""
    rerank_provider_id: str = ""      # provider whose stored (encrypted) key authenticates the hosted reranker
    rerank_onnx_dir: str = ""         # local: directory with model.onnx + tokenizer.json
    tokenizer_dir: str = ""           # optional: <dir>/<model name with / as __>/tokenizer.json for exact chunk sizes

    # Playground (raise for load tests only)
    playground_rpm: int = 30

    # Ingestion (Phase 3)
    clamd_host: str = ""              # optional ClamAV daemon; empty = no virus scan
    clamd_port: int = 3310
    clamav_required: bool = False     # true: refuse uploads while the scanner is unreachable
    crawler_user_agent: str = "OneChatBot/1.0 (+https://onechat.example/bot)"

    # Platform admin bootstrap (used once by `onechat create-platform-admin`)

    @field_validator("console_origins")
    @classmethod
    def _strip(cls, v: str) -> str:
        return ",".join(o.strip().rstrip("/") for o in v.split(",") if o.strip())

    @property
    def console_origin_list(self) -> list[str]:
        return [o for o in self.console_origins.split(",") if o]

    @property
    def is_production(self) -> bool:
        return self.env == "production"

    def require_secrets(self) -> None:
        missing = [n for n in ("keks", "key_fingerprint_pepper", "jwt_signing_keys", "url_signing_key", "ip_hash_key")
                   if not getattr(self, n)]
        if missing:
            raise RuntimeError("Missing secrets: " + ", ".join("ONECHAT_" + m.upper() for m in missing)
                               + ". Run `onechat generate-secrets` and put the output in .env.")


@lru_cache
def get_settings() -> Settings:
    return Settings()
