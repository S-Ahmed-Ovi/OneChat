"""Request bodies. Responses are plain dicts shaped by the services (documented in the OpenAPI examples)."""
from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class Body(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


# ---------------------------------------------------------------- auth
class RegisterIn(Body):
    email: str = Field(max_length=254)
    password: str = Field(min_length=1, max_length=256)
    full_name: str = Field(min_length=1, max_length=120)
    company: str = Field(min_length=2, max_length=120)
    slug: str | None = Field(default=None, max_length=48)
    locale: Literal["en", "bn"] = "en"
    plan: Literal["free", "starter", "growth"] = "free"
    notice_version: int = Field(ge=1)
    accept_notice: bool


class LoginIn(Body):
    email: str = Field(max_length=254)
    password: str = Field(min_length=1, max_length=256)


class StyleIn(Body):
    style: dict[str, Any]
    expected_version: int | None = None


class PasswordChangeIn(Body):
    current_password: str = Field(min_length=1, max_length=256)
    new_password: str = Field(min_length=1, max_length=256)


class AccountIn(Body):
    full_name: str = Field(min_length=1, max_length=120)
    locale: Literal["en", "bn"] = "en"


# ---------------------------------------------------------------- tenant self-service
class ConsentIn(Body):
    notice_version: int = Field(ge=1)


class WidgetKeyIn(Body):
    name: str = Field(min_length=1, max_length=80)
    allowed_origins: list[str] = Field(default_factory=list, max_length=20)


class WidgetKeyPatch(Body):
    name: str | None = Field(default=None, min_length=1, max_length=80)
    allowed_origins: list[str] | None = Field(default=None, max_length=20)


class LlmTestIn(Body):
    message: str = Field(min_length=1, max_length=2000)
    max_tokens: int = Field(default=200, ge=1, le=2000)


# ---------------------------------------------------------------- platform
class ReasonIn(Body):
    reason: str = Field(default="", max_length=500)


class ProcessingPolicyIn(Body):
    processing_mode: Literal["standard", "private"]
    embedding_profile_id: str | None = None


class ModelListIn(Body):
    model_ids: list[str] = Field(max_length=10)


class UserPatch(Body):
    status: Literal["active", "disabled"] | None = None
    is_platform_admin: bool | None = None


class PlanIn(Body):
    code: str = Field(pattern=r"^[a-z0-9_-]{2,32}$")
    name: str = Field(min_length=1, max_length=60)
    monthly_messages: int = Field(ge=0)
    max_documents: int = Field(ge=0)
    max_storage_bytes: int = Field(ge=0)
    max_file_bytes: int = Field(ge=1, le=52_428_800)
    max_web_sources: int = Field(default=0, ge=0)
    max_pages_per_crawl: int = Field(default=0, ge=0)
    answer_cache_ttl_s: int = Field(default=86400, ge=0)
    reranker_mode: Literal["none", "hosted", "local"] = "none"
    rate_limit_rpm: int = Field(default=60, ge=1)
    max_concurrent_chats: int = Field(default=5, ge=1)
    message_retention_days: int = Field(default=90, ge=1)
    allows_private_processing: bool = False
    price_minor: int | None = Field(default=None, ge=0)
    currency: str = Field(default="BDT", pattern=r"^[A-Z]{3}$")
    is_public: bool = True


class PlanPatch(Body):
    name: str | None = None
    monthly_messages: int | None = Field(default=None, ge=0)
    max_documents: int | None = Field(default=None, ge=0)
    max_storage_bytes: int | None = Field(default=None, ge=0)
    max_file_bytes: int | None = Field(default=None, ge=1, le=52_428_800)
    max_web_sources: int | None = Field(default=None, ge=0)
    rate_limit_rpm: int | None = Field(default=None, ge=1)
    max_concurrent_chats: int | None = Field(default=None, ge=1)
    message_retention_days: int | None = Field(default=None, ge=1)
    allows_private_processing: bool | None = None
    price_minor: int | None = Field(default=None, ge=0)
    is_public: bool | None = None


class ProviderIn(Body):
    kind: Literal["openai", "anthropic", "groq", "gemini", "openrouter", "openai_compatible"]
    name: str = Field(min_length=1, max_length=60)
    base_url: str | None = Field(default=None, max_length=300)
    trains_on_api_data: Literal["no", "yes", "unknown"] | None = None
    retention_summary: str = Field(default="", max_length=300)
    zdr_mode: Literal["none", "account", "request"] = "none"
    request_privacy_options: dict[str, Any] = Field(default_factory=dict)
    paid_tier_confirmed: bool = False
    connect_timeout_ms: int = Field(default=2000, ge=200, le=30000)
    first_token_timeout_ms: int = Field(default=4000, ge=500, le=60000)
    total_timeout_ms: int = Field(default=30000, ge=1000, le=300000)


class ProviderPatch(Body):
    name: str | None = Field(default=None, min_length=1, max_length=60)
    base_url: str | None = Field(default=None, max_length=300)
    trains_on_api_data: Literal["no", "yes", "unknown"] | None = None
    retention_summary: str | None = Field(default=None, max_length=300)
    zdr_mode: Literal["none", "account", "request"] | None = None
    request_privacy_options: dict[str, Any] | None = None
    paid_tier_confirmed: bool | None = None
    is_enabled: bool | None = None
    connect_timeout_ms: int | None = Field(default=None, ge=200, le=30000)
    first_token_timeout_ms: int | None = Field(default=None, ge=500, le=60000)
    total_timeout_ms: int | None = Field(default=None, ge=1000, le=300000)


class KeyIn(Body):
    label: str = Field(default="Key", max_length=80)
    secret: str = Field(min_length=8, max_length=500)


class KeyStatusIn(Body):
    status: Literal["active", "disabled"]


class KeyTestIn(Body):
    model_name: str = Field(min_length=1, max_length=120)


class PriceIn(Body):
    input_micros_per_mtok: int = Field(ge=0)
    output_micros_per_mtok: int = Field(ge=0)
    cached_input_micros_per_mtok: int | None = Field(default=None, ge=0)
    effective_from: datetime | None = None


class ModelIn(Body):
    provider_id: str
    model_name: str = Field(min_length=1, max_length=120)
    display_name: str | None = Field(default=None, max_length=120)
    context_window: int = Field(default=128000, ge=1)
    max_output_tokens: int = Field(default=4096, ge=1)
    supports_prompt_cache: bool = False
    price: PriceIn | None = None


class ProfileIn(Body):
    name: str = Field(min_length=1, max_length=80)
    backend: Literal["hosted", "local_tei"]
    provider_id: str | None = None
    base_url: str | None = None
    model_name: str = Field(min_length=1, max_length=120)
    dimension: int = Field(ge=32, le=4096)
    max_input_tokens: int = Field(ge=16, le=32768)
    query_prefix: str = Field(default="", max_length=60)
    passage_prefix: str = Field(default="", max_length=60)
    normalize: bool = True
    make_default: bool = False


class SubscriptionPatch(Body):
    status: Literal["trialing", "active", "past_due", "paused", "canceled"] | None = None
    grace_days: int | None = Field(default=None, ge=0, le=90)
    trial_ends_at: datetime | None = None
    cancel_at: datetime | None = None
    plan_code: str | None = None


class MarkPaidIn(Body):
    amount_minor: int = Field(ge=0)
    currency: str = Field(default="BDT", pattern=r"^[A-Za-z]{3}$")
    method: Literal["manual", "bank_transfer", "mobile_wallet", "card", "cash", "other"] = "manual"
    reference: str | None = Field(default=None, max_length=120)
    period_start: datetime
    period_end: datetime
    note: str | None = Field(default=None, max_length=500)

    @field_validator("period_end")
    @classmethod
    def _after(cls, v: datetime, info):
        start = info.data.get("period_start")
        if start and v <= start:
            raise ValueError("must be after period_start")
        return v


class NoticeIn(Body):
    body_en: str = Field(min_length=50, max_length=8000)
    body_bn: str = Field(min_length=50, max_length=8000)


# ---------------------------------------------------------------- knowledge & playground (Phase 2)
class PlaygroundIn(Body):
    question: str = Field(min_length=1, max_length=2000)
    conversation_id: str | None = Field(default=None, max_length=40)
    draft_style: dict | None = None   # unsaved assistant style to try; such runs never use the cache
    reranker: Literal["none", "hosted", "local"] | None = None
    use_cache: bool = True


class FeedbackIn(Body):
    value: int = Field(ge=-1, le=1)
    note: str | None = Field(default=None, max_length=500)


class GlossaryIn(Body):
    canonical: str = Field(min_length=1, max_length=80)
    variants_en: list[str] = Field(default_factory=list, max_length=30)
    variants_roman: list[str] = Field(default_factory=list, max_length=30)
    variants_bn: list[str] = Field(default_factory=list, max_length=30)
    expand_bn: str = Field(default="", max_length=300)
    expand_en: str = Field(default="", max_length=300)
    in_scope: bool = True


class PatternIn(Body):
    name: str = Field(min_length=1, max_length=40)
    kind: Literal["regex", "keywords"]
    pattern: str = Field(default="", max_length=300)
    keywords: list[str] = Field(default_factory=list, max_length=200)
    normalize: Literal["upper_nospace", "lower", "none"] = "upper_nospace"
    mode: Literal["boost", "filter"] = "boost"
    boost: float = Field(default=2.0, ge=0, le=10)
    is_enabled: bool = True


# ---------------------------------------------------------------- ingestion (Phase 3)
class WebSourceIn(Body):
    root_url: str = Field(min_length=8, max_length=2000)
    include_patterns: list[str] = Field(default_factory=list, max_length=50)
    exclude_patterns: list[str] = Field(default_factory=list, max_length=50)
    max_depth: int = Field(default=3, ge=0, le=10)
    max_pages: int | None = Field(default=None, ge=1, le=5000)
    recrawl_seconds: int | None = Field(default=None, ge=3600, le=90 * 86400)


class WebSourcePatch(Body):
    include_patterns: list[str] | None = Field(default=None, max_length=50)
    exclude_patterns: list[str] | None = Field(default=None, max_length=50)
    max_depth: int | None = Field(default=None, ge=0, le=10)
    max_pages: int | None = Field(default=None, ge=1, le=5000)
    recrawl_seconds: int | None = Field(default=None, ge=3600, le=90 * 86400)
    is_enabled: bool | None = None


# ---------------------------------------------------------------- FAQs (Phase 4)
class FaqIn(Body):
    question_en: str | None = Field(default=None, max_length=500)
    question_bn: str | None = Field(default=None, max_length=500)
    answer_en: str | None = Field(default=None, max_length=4000)
    answer_bn: str | None = Field(default=None, max_length=4000)
    aliases: list[str] = Field(default_factory=list, max_length=30)
    is_enabled: bool = True
    sort_order: int = 0
    translate_missing: bool = True


class FaqPatch(Body):
    question_en: str | None = Field(default=None, max_length=500)
    question_bn: str | None = Field(default=None, max_length=500)
    answer_en: str | None = Field(default=None, max_length=4000)
    answer_bn: str | None = Field(default=None, max_length=4000)
    aliases: list[str] | None = Field(default=None, max_length=30)
    is_enabled: bool | None = None
    sort_order: int | None = None
    translate_missing: bool = True


# ---------------------------------------------------------------- Phase 5: widget and settings
class WidgetSessionIn(Body):
    key: str = Field(min_length=10, max_length=40)
    visitor: str | None = Field(default=None, max_length=64)


class WidgetChatIn(Body):
    question: str = Field(min_length=1, max_length=1000)
    conversation_id: str | None = Field(default=None, max_length=40)
    lang: Literal["bn", "en"] | None = None


class WidgetFeedbackIn(Body):
    conversation_id: str = Field(min_length=1, max_length=40)
    message_id: str = Field(min_length=1, max_length=40)
    value: int = Field(ge=-1, le=1)
    note: str | None = Field(default=None, max_length=500)


class SettingsIn(BaseModel):
    """The full settings document (see GET); unknown keys are dropped by validation."""
    data: dict
    expected_version: int | None = None


# ---------------------------------------------------------------- Phase 6: platform admin
class BulkTenantsIn(Body):
    action: Literal["approve", "reject", "suspend", "reactivate"]
    ids: list[uuid.UUID] = Field(min_length=1, max_length=50)
    reason: str = Field(default="", max_length=500)
