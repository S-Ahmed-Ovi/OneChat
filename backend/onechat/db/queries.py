"""Every SQL statement used in Phase 1, by area. See onechat/db/sql.py for the rules."""
from __future__ import annotations

from .sql import APP, GATEWAY, PLATFORM, stmt

# ============================================================================ users & auth (platform role)
USER_COLS = ("id, email, password_hash, full_name, is_platform_admin, status, email_verified_at, locale, created_at, "
             "last_login_at, must_change_password")

USER_BY_EMAIL = stmt("user_by_email", PLATFORM, f"SELECT {USER_COLS} FROM users WHERE email = :email")
USER_BY_ID = stmt("user_by_id", PLATFORM, f"SELECT {USER_COLS} FROM users WHERE id = :id")
USER_INSERT = stmt("user_insert", PLATFORM, """
INSERT INTO users (id, email, password_hash, full_name, locale, is_platform_admin, email_verified_at)
VALUES (:id, :email, :password_hash, :full_name, :locale, :is_platform_admin,
        CASE WHEN CAST(:verified AS boolean) THEN now() END)""")
USER_LOGIN_OK = stmt("user_login_ok", PLATFORM,
                     "UPDATE users SET last_login_at = now(), password_hash = COALESCE(:new_hash, password_hash) WHERE id = :id")
USER_SET_PASSWORD = stmt("user_set_password", PLATFORM, """
UPDATE users SET password_hash = :password_hash, must_change_password = :must_change WHERE id = :id""")
USER_SET_PROFILE = stmt("user_set_profile", PLATFORM, """
UPDATE users SET full_name = :full_name, locale = :locale WHERE id = :id""")
USERS_LIST = stmt("users_list", PLATFORM, """
SELECT u.id, u.email, u.full_name, u.is_platform_admin, u.status, u.must_change_password, u.created_at, u.last_login_at,
       (SELECT count(*) FROM memberships m WHERE m.user_id = u.id) AS tenant_count
FROM users u
WHERE (CAST(:q AS text) IS NULL OR u.email ILIKE '%' || CAST(:q AS text) || '%' OR u.full_name ILIKE '%' || CAST(:q AS text) || '%')
  AND (CAST(:before AS timestamptz) IS NULL OR u.created_at < CAST(:before AS timestamptz))
ORDER BY u.created_at DESC LIMIT :limit""")
USER_UPDATE_ADMIN = stmt("user_update_admin", PLATFORM, """
UPDATE users SET status = COALESCE(:status, status), is_platform_admin = COALESCE(:is_platform_admin, is_platform_admin)
WHERE id = :id RETURNING id, email, status, is_platform_admin""")
COUNT_PLATFORM_ADMINS = stmt("count_platform_admins", PLATFORM,
                             "SELECT count(*) FROM users WHERE is_platform_admin AND status = 'active'")

MEMBERSHIPS_FOR_USER = stmt("memberships_for_user", PLATFORM, """
SELECT m.tenant_id, m.role, t.slug, t.name, t.status, t.status_reason
FROM memberships m JOIN tenants t ON t.id = m.tenant_id
WHERE m.user_id = :user_id AND t.deleted_at IS NULL ORDER BY t.created_at""")

REFRESH_INSERT = stmt("refresh_insert", PLATFORM, """
INSERT INTO refresh_tokens (id, user_id, family_id, token_hash, expires_at, user_agent, ip)
VALUES (:id, :user_id, :family_id, :token_hash, :expires_at, :user_agent, CAST(:ip AS inet))""")
REFRESH_BY_HASH = stmt("refresh_by_hash", PLATFORM, """
SELECT id, user_id, family_id, expires_at, revoked_at, replaced_by FROM refresh_tokens
WHERE token_hash = :token_hash FOR UPDATE""")
REFRESH_REVOKE = stmt("refresh_revoke", PLATFORM,
                      "UPDATE refresh_tokens SET revoked_at = now(), replaced_by = :replaced_by WHERE id = :id AND revoked_at IS NULL")
REFRESH_REVOKE_FAMILY = stmt("refresh_revoke_family", PLATFORM,
                             "UPDATE refresh_tokens SET revoked_at = now() WHERE family_id = :family_id AND revoked_at IS NULL")
REFRESH_REVOKE_USER = stmt("refresh_revoke_user", PLATFORM,
                           "UPDATE refresh_tokens SET revoked_at = now() WHERE user_id = :user_id AND revoked_at IS NULL")

# ============================================================================ registration (platform role)
PLAN_BY_CODE = stmt("plan_by_code", PLATFORM, "SELECT id, code, name, allows_private_processing FROM plans WHERE code = :code")
TENANT_SLUG_TAKEN = stmt("tenant_slug_taken", PLATFORM, "SELECT EXISTS (SELECT 1 FROM tenants WHERE slug = :slug)")
TENANT_INSERT = stmt("tenant_insert", PLATFORM,
                     "INSERT INTO tenants (id, slug, name, plan_id) VALUES (:id, :slug, :name, :plan_id)")
MEMBERSHIP_INSERT = stmt("membership_insert", PLATFORM,
                         "INSERT INTO memberships (tenant_id, user_id, role) VALUES (:tenant_id, :user_id, CAST(:role AS member_role))")
CONSENT_INSERT = stmt("consent_insert", PLATFORM, """
INSERT INTO tenant_consents (id, tenant_id, user_id, notice_version, processing_mode, ip, user_agent)
VALUES (:id, :tenant_id, :user_id, :notice_version, :processing_mode, CAST(:ip AS inet), :user_agent)""")
SUBSCRIPTION_INSERT = stmt("subscription_insert", PLATFORM, """
INSERT INTO subscriptions (tenant_id, plan_id, status, current_period_start, current_period_end, trial_ends_at)
VALUES (:tenant_id, :plan_id, 'trialing', :period_start, :period_end, :period_end)""")
SETTINGS_INSERT = stmt("settings_insert", PLATFORM, """
INSERT INTO tenant_settings (tenant_id, version, data, is_active, created_by)
VALUES (:tenant_id, 1, CAST(:data AS jsonb), true, :created_by)""")
NOTICE_CURRENT = stmt("notice_current", PLATFORM,
                      "SELECT version, body_en, body_bn, published_at FROM processing_notices ORDER BY version DESC LIMIT 1")
NOTICES_LIST = stmt("notices_list", PLATFORM,
                    "SELECT version, body_en, body_bn, published_at FROM processing_notices ORDER BY version DESC")
NOTICE_INSERT = stmt("notice_insert", PLATFORM, """
INSERT INTO processing_notices (version, body_en, body_bn)
SELECT COALESCE(max(version), 0) + 1, :body_en, :body_bn FROM processing_notices RETURNING version, published_at""")


# ============================================================================ audit
AUDIT_INSERT_PLATFORM = stmt("audit_insert_platform", PLATFORM, """
INSERT INTO audit_log (actor_user_id, actor_kind, tenant_id, action, target_type, target_id, before, after, ip, user_agent, request_id)
VALUES (:actor_user_id, :actor_kind, :tenant_id, :action, :target_type, :target_id,
        CAST(:before AS jsonb), CAST(:after AS jsonb), CAST(:ip AS inet), :user_agent, :request_id)""")
AUDIT_INSERT_APP = stmt("audit_insert_app", APP, """
INSERT INTO audit_log (actor_user_id, actor_kind, tenant_id, action, target_type, target_id, before, after, ip, user_agent, request_id)
VALUES (:actor_user_id, 'user', app_tenant_id(), :action, :target_type, :target_id,
        CAST(:before AS jsonb), CAST(:after AS jsonb), CAST(:ip AS inet), :user_agent, :request_id)""", tenant=True)
AUDIT_LIST_PLATFORM = stmt("audit_list_platform", PLATFORM, """
SELECT a.id, a.occurred_at, a.actor_user_id, u.email AS actor_email, a.actor_kind, a.tenant_id, a.action,
       a.target_type, a.target_id, a.before, a.after, a.request_id
FROM audit_log a LEFT JOIN users u ON u.id = a.actor_user_id
WHERE (CAST(:tenant_id AS uuid) IS NULL OR a.tenant_id = CAST(:tenant_id AS uuid))
  AND (CAST(:action AS text) IS NULL OR a.action LIKE CAST(:action AS text) || '%')
  AND (CAST(:actor_user_id AS uuid) IS NULL OR a.actor_user_id = CAST(:actor_user_id AS uuid))
  AND (CAST(:before_id AS bigint) IS NULL OR a.id < CAST(:before_id AS bigint))
ORDER BY a.id DESC LIMIT :limit""")
AUDIT_LIST_APP = stmt("audit_list_app", APP, """
SELECT id, occurred_at, actor_user_id, actor_kind, action, target_type, target_id, request_id FROM audit_log
WHERE (CAST(:before_id AS bigint) IS NULL OR id < CAST(:before_id AS bigint)) ORDER BY id DESC LIMIT :limit""", tenant=True)

# ============================================================================ tenants (platform role)
TENANT_COLS = """t.id, t.slug, t.name, t.status, t.status_reason, t.plan_id, p.code AS plan_code, t.processing_mode,
  t.embedding_profile_id, t.index_tier, t.index_generation, t.kb_version, t.config_version, t.cache_epoch,
  t.created_at, t.approved_at, t.provisioned_at"""
TENANTS_LIST = stmt("tenants_list", PLATFORM, f"""
SELECT {TENANT_COLS},
  (SELECT u.email FROM memberships m JOIN users u ON u.id = m.user_id
   WHERE m.tenant_id = t.id AND m.role = 'tenant_admin' ORDER BY m.created_at LIMIT 1) AS owner_email
FROM tenants t JOIN plans p ON p.id = t.plan_id
WHERE t.deleted_at IS NULL
  AND (CAST(:status AS tenant_status) IS NULL OR t.status = CAST(:status AS tenant_status))
  AND (CAST(:q AS text) IS NULL OR t.name ILIKE '%' || CAST(:q AS text) || '%' OR t.slug ILIKE '%' || CAST(:q AS text) || '%')
  AND (CAST(:before AS timestamptz) IS NULL OR t.created_at < CAST(:before AS timestamptz))
ORDER BY t.created_at DESC LIMIT :limit""")
TENANT_GET = stmt("tenant_get", PLATFORM, f"SELECT {TENANT_COLS} FROM tenants t JOIN plans p ON p.id = t.plan_id WHERE t.id = :id")
TENANT_SET_STATUS = stmt("tenant_set_status", PLATFORM, """
UPDATE tenants SET status = CAST(:status AS tenant_status), status_reason = :reason WHERE id = :id RETURNING id, status""")
TENANT_APPROVE = stmt("tenant_approve", PLATFORM, """
UPDATE tenants SET approved_at = now(), approved_by = :approved_by,
       embedding_profile_id = COALESCE(embedding_profile_id, :profile_id)
WHERE id = :id AND status = 'pending' RETURNING id""")
TENANT_MARK_PROVISIONED = stmt("tenant_mark_provisioned", PLATFORM, """
UPDATE tenants SET status = 'active', provisioned_at = now(), status_reason = NULL,
       index_embedding_profile_id = COALESCE(index_embedding_profile_id, embedding_profile_id) WHERE id = :id RETURNING id""")
TENANT_SET_PLAN = stmt("tenant_set_plan", PLATFORM, "UPDATE tenants SET plan_id = :plan_id WHERE id = :id RETURNING id")
TENANT_SET_PROCESSING = stmt("tenant_set_processing", PLATFORM, """
UPDATE tenants SET processing_mode = :mode, embedding_profile_id = :profile_id,
       reindex_target_generation = CASE WHEN embedding_profile_id IS DISTINCT FROM CAST(:profile_id AS uuid)
                                        THEN index_generation + 1 ELSE reindex_target_generation END
WHERE id = :id RETURNING id, processing_mode, embedding_profile_id, reindex_target_generation""")
TENANT_DELETE = stmt("tenant_delete", PLATFORM, "DELETE FROM tenants WHERE id = :id")
TENANT_OWNERS = stmt("tenant_owners", PLATFORM, """
SELECT u.id, u.email, u.locale FROM memberships m JOIN users u ON u.id = m.user_id
WHERE m.tenant_id = :tenant_id AND m.role = 'tenant_admin'""")
WIDGET_KEY_INSERT_PLATFORM = stmt("widget_key_insert_platform", PLATFORM, """
INSERT INTO widget_keys (id, tenant_id, public_key, name, allowed_origins)
VALUES (:id, :tenant_id, :public_key, :name, :allowed_origins)""")
WIDGET_KEY_COUNT_PLATFORM = stmt("widget_key_count_platform", PLATFORM,
                                 "SELECT count(*) FROM widget_keys WHERE tenant_id = :tenant_id")
JOB_INSERT = stmt("job_insert", PLATFORM, """
INSERT INTO ingestion_jobs (id, tenant_id, kind, status, params) VALUES (:id, :tenant_id, :kind, 'queued', CAST(:params AS jsonb))""")
JOB_UPDATE = stmt("job_update", PLATFORM, """
UPDATE ingestion_jobs SET status = :status, stage = :stage, progress = :progress, error_code = :error_code,
       error_detail = :error_detail, attempts = attempts + CASE WHEN :status = 'running' THEN 1 ELSE 0 END,
       started_at = CASE WHEN :status = 'running' THEN now() ELSE started_at END,
       finished_at = CASE WHEN :status IN ('succeeded','failed','cancelled') THEN now() END
WHERE id = :id""")
JOBS_FOR_TENANT_PLATFORM = stmt("jobs_for_tenant_platform", PLATFORM, """
SELECT id, kind, status, stage, progress, error_code, created_at, started_at, finished_at FROM ingestion_jobs
WHERE tenant_id = :tenant_id ORDER BY created_at DESC LIMIT :limit""")

# ============================================================================ plans
PLAN_COLS = """id, code, name, monthly_messages, max_documents, max_storage_bytes, max_file_bytes, max_web_sources,
  max_pages_per_crawl, index_replicas, answer_cache_ttl_s, reranker_mode, rate_limit_rpm, max_concurrent_chats,
  message_retention_days, allows_private_processing, price_minor, currency, is_public"""
PLANS_LIST = stmt("plans_list", PLATFORM, f"""
SELECT {PLAN_COLS},
  ARRAY(SELECT pmp.model_id::text FROM plan_model_policies pmp WHERE pmp.plan_id = plans.id ORDER BY pmp.position) AS model_ids
FROM plans ORDER BY monthly_messages""")
PLAN_GET = stmt("plan_get", PLATFORM, f"SELECT {PLAN_COLS} FROM plans WHERE id = :id")
PLAN_INSERT = stmt("plan_insert", PLATFORM, f"""
INSERT INTO plans (code, name, monthly_messages, max_documents, max_storage_bytes, max_file_bytes, max_web_sources,
  max_pages_per_crawl, answer_cache_ttl_s, reranker_mode, rate_limit_rpm, max_concurrent_chats, message_retention_days,
  allows_private_processing, price_minor, currency, is_public)
VALUES (:code, :name, :monthly_messages, :max_documents, :max_storage_bytes, :max_file_bytes, :max_web_sources,
  :max_pages_per_crawl, :answer_cache_ttl_s, :reranker_mode, :rate_limit_rpm, :max_concurrent_chats, :message_retention_days,
  :allows_private_processing, :price_minor, :currency, :is_public)
RETURNING {PLAN_COLS}""")
PLAN_UPDATE = stmt("plan_update", PLATFORM, f"""
UPDATE plans SET name = COALESCE(:name, name), monthly_messages = COALESCE(:monthly_messages, monthly_messages),
  max_documents = COALESCE(:max_documents, max_documents), max_storage_bytes = COALESCE(:max_storage_bytes, max_storage_bytes),
  max_file_bytes = COALESCE(:max_file_bytes, max_file_bytes), max_web_sources = COALESCE(:max_web_sources, max_web_sources),
  rate_limit_rpm = COALESCE(:rate_limit_rpm, rate_limit_rpm), max_concurrent_chats = COALESCE(:max_concurrent_chats, max_concurrent_chats),
  message_retention_days = COALESCE(:message_retention_days, message_retention_days),
  allows_private_processing = COALESCE(:allows_private_processing, allows_private_processing),
  price_minor = COALESCE(:price_minor, price_minor), is_public = COALESCE(:is_public, is_public)
WHERE id = :id RETURNING {PLAN_COLS}""")

# ============================================================================ providers, keys, models (platform)
PROVIDER_COLS = """id, kind, name, base_url, balance_mode, connect_timeout_ms, first_token_timeout_ms, total_timeout_ms,
  trains_on_api_data, retention_summary, zdr_mode, request_privacy_options, paid_tier_confirmed, is_enabled, created_at"""
PROVIDERS_LIST = stmt("providers_list", PLATFORM, f"SELECT {PROVIDER_COLS} FROM providers ORDER BY name")
PROVIDER_GET = stmt("provider_get", PLATFORM, f"SELECT {PROVIDER_COLS} FROM providers WHERE id = :id")
PROVIDER_INSERT = stmt("provider_insert", PLATFORM, f"""
INSERT INTO providers (id, kind, name, base_url, balance_mode, trains_on_api_data, retention_summary, zdr_mode,
  request_privacy_options, paid_tier_confirmed, connect_timeout_ms, first_token_timeout_ms, total_timeout_ms)
VALUES (:id, :kind, :name, :base_url, :balance_mode, :trains_on_api_data, :retention_summary, :zdr_mode,
  CAST(:request_privacy_options AS jsonb), :paid_tier_confirmed, :connect_timeout_ms, :first_token_timeout_ms, :total_timeout_ms)
RETURNING {PROVIDER_COLS}""")
PROVIDER_UPDATE = stmt("provider_update", PLATFORM, f"""
UPDATE providers SET name = COALESCE(:name, name), base_url = COALESCE(:base_url, base_url),
  balance_mode = COALESCE(:balance_mode, balance_mode), trains_on_api_data = COALESCE(:trains_on_api_data, trains_on_api_data),
  retention_summary = COALESCE(:retention_summary, retention_summary), zdr_mode = COALESCE(:zdr_mode, zdr_mode),
  request_privacy_options = COALESCE(CAST(:request_privacy_options AS jsonb), request_privacy_options),
  paid_tier_confirmed = COALESCE(:paid_tier_confirmed, paid_tier_confirmed), is_enabled = COALESCE(:is_enabled, is_enabled),
  connect_timeout_ms = COALESCE(:connect_timeout_ms, connect_timeout_ms),
  first_token_timeout_ms = COALESCE(:first_token_timeout_ms, first_token_timeout_ms),
  total_timeout_ms = COALESCE(:total_timeout_ms, total_timeout_ms)
WHERE id = :id RETURNING {PROVIDER_COLS}""")
PROVIDER_DELETE = stmt("provider_delete", PLATFORM, "DELETE FROM providers WHERE id = :id")
# What still refers to a provider; it can only be deleted when all of these are zero (usage history is never lost).
PROVIDER_USE = stmt("provider_use", PLATFORM, """
SELECT (SELECT count(*) FROM usage_events WHERE provider_id = :id) AS usage,
       (SELECT count(*) FROM plan_model_policies pm JOIN models m ON m.id = pm.model_id WHERE m.provider_id = :id) AS plans,
       (SELECT count(*) FROM tenant_model_assignments ta JOIN models m ON m.id = ta.model_id WHERE m.provider_id = :id) AS workspaces,
       (SELECT count(*) FROM embedding_profiles WHERE provider_id = :id) AS profiles""")

KEY_META_COLS = "id, provider_id, label, kek_id, key_last4, status, last_used_at, last_test_at, last_test_ok, last_test_detail, created_at, rotated_at"
KEY_INSERT = stmt("key_insert", PLATFORM, """
INSERT INTO provider_keys (id, provider_id, label, ciphertext, nonce, wrapped_dek, kek_id, key_last4, fingerprint, created_by)
VALUES (:id, :provider_id, :label, :ciphertext, :nonce, :wrapped_dek, :kek_id, :key_last4, :fingerprint, :created_by)""")
KEY_FINGERPRINT_EXISTS = stmt("key_fingerprint_exists", PLATFORM,
                              "SELECT EXISTS (SELECT 1 FROM provider_keys WHERE fingerprint = :fingerprint)")
KEYS_LIST = stmt("keys_list", PLATFORM, f"SELECT {KEY_META_COLS} FROM provider_keys WHERE provider_id = :provider_id ORDER BY created_at")
KEY_META = stmt("key_meta", PLATFORM, f"SELECT {KEY_META_COLS} FROM provider_keys WHERE id = :id AND provider_id = :provider_id")
# Only a key that is no longer active can be deleted. usage_events keep the key's id (no foreign key), so history stays.
KEY_DELETE = stmt("key_delete", PLATFORM,
                  "DELETE FROM provider_keys WHERE id = :id AND provider_id = :provider_id AND status <> 'active' RETURNING key_last4")
KEY_STATUS = stmt("key_status", PLATFORM, "SELECT status FROM provider_keys WHERE id = :id AND provider_id = :provider_id")
KEY_SET_STATUS = stmt("key_set_status", PLATFORM,
                      "UPDATE provider_keys SET status = :status WHERE id = :id AND provider_id = :provider_id")
KEY_TEST_RESULT = stmt("key_test_result", PLATFORM, """
UPDATE provider_keys SET last_test_at = now(), last_test_ok = :ok, last_test_detail = :detail WHERE id = :id""")
KEY_REWRAP = stmt("key_rewrap", PLATFORM, """
UPDATE provider_keys SET wrapped_dek = :wrapped_dek, kek_id = :kek_id, rotated_at = now() WHERE id = :id AND kek_id = :old_kek_id""")

MODEL_COLS = "id, provider_id, model_name, display_name, context_window, max_output_tokens, supports_prompt_cache, is_enabled"
MODELS_LIST = stmt("models_list", PLATFORM, """
SELECT m.id, m.provider_id, m.model_name, m.display_name, m.context_window, m.max_output_tokens, m.supports_prompt_cache,
       m.is_enabled, p.name AS provider_name,
       (SELECT row_to_json(x) FROM (SELECT effective_from, input_micros_per_mtok, cached_input_micros_per_mtok, output_micros_per_mtok
         FROM model_prices mp WHERE mp.model_id = m.id AND mp.effective_from <= now()
         ORDER BY effective_from DESC LIMIT 1) x) AS current_price
FROM models m JOIN providers p ON p.id = m.provider_id ORDER BY p.name, m.display_name""")
MODEL_INSERT = stmt("model_insert", PLATFORM, f"""
INSERT INTO models (id, provider_id, model_name, display_name, context_window, max_output_tokens, supports_prompt_cache)
VALUES (:id, :provider_id, :model_name, :display_name, :context_window, :max_output_tokens, :supports_prompt_cache)
RETURNING {MODEL_COLS}""")
MODEL_UPDATE = stmt("model_update", PLATFORM, f"""
UPDATE models SET display_name = COALESCE(:display_name, display_name), context_window = COALESCE(:context_window, context_window),
  max_output_tokens = COALESCE(:max_output_tokens, max_output_tokens), is_enabled = COALESCE(:is_enabled, is_enabled)
WHERE id = :id RETURNING {MODEL_COLS}""")
PRICE_INSERT = stmt("price_insert", PLATFORM, """
INSERT INTO model_prices (model_id, effective_from, input_micros_per_mtok, cached_input_micros_per_mtok, output_micros_per_mtok)
VALUES (:model_id, :effective_from, :input_micros_per_mtok, :cached_input_micros_per_mtok, :output_micros_per_mtok)""")
PLAN_MODELS_CLEAR = stmt("plan_models_clear", PLATFORM, "DELETE FROM plan_model_policies WHERE plan_id = :plan_id")
PLAN_MODEL_INSERT = stmt("plan_model_insert", PLATFORM,
                         "INSERT INTO plan_model_policies (plan_id, model_id, position) VALUES (:plan_id, :model_id, :position)")
TENANT_MODELS_CLEAR = stmt("tenant_models_clear", PLATFORM, "DELETE FROM tenant_model_assignments WHERE tenant_id = :tenant_id")
TENANT_MODEL_INSERT = stmt("tenant_model_insert", PLATFORM, """
INSERT INTO tenant_model_assignments (tenant_id, model_id, position, assigned_by) VALUES (:tenant_id, :model_id, :position, :assigned_by)""")

# ============================================================================ embedding profiles (platform)
PROFILE_COLS = "id, name, backend, provider_id, base_url, model_name, dimension, max_input_tokens, query_prefix, passage_prefix, normalize, is_private, is_default"
PROFILES_LIST = stmt("profiles_list", PLATFORM, f"SELECT {PROFILE_COLS} FROM embedding_profiles ORDER BY is_private, name")
PROFILE_GET = stmt("profile_get", PLATFORM, f"SELECT {PROFILE_COLS} FROM embedding_profiles WHERE id = :id")
PROFILE_DEFAULT = stmt("profile_default", PLATFORM,
                       f"SELECT {PROFILE_COLS} FROM embedding_profiles WHERE is_default AND is_private = :is_private")
PROFILE_INSERT = stmt("profile_insert", PLATFORM, f"""
INSERT INTO embedding_profiles (id, name, backend, provider_id, base_url, model_name, dimension, max_input_tokens,
  query_prefix, passage_prefix, normalize, is_private)
VALUES (:id, :name, :backend, :provider_id, :base_url, :model_name, :dimension, :max_input_tokens,
  :query_prefix, :passage_prefix, :normalize, :is_private)
RETURNING {PROFILE_COLS}""")
PROFILE_CLEAR_DEFAULT = stmt("profile_clear_default", PLATFORM,
                             "UPDATE embedding_profiles SET is_default = false WHERE is_private = :is_private AND is_default")
PROFILE_SET_DEFAULT = stmt("profile_set_default", PLATFORM,
                           f"UPDATE embedding_profiles SET is_default = true WHERE id = :id RETURNING {PROFILE_COLS}")

# ============================================================================ subscriptions & payments
SUB_COLS = """s.tenant_id, s.plan_id, p.code AS plan_code, s.status, s.billing_mode, s.current_period_start,
  s.current_period_end, s.trial_ends_at, s.grace_days, s.cancel_at, s.updated_at"""
SUBSCRIPTION_GET = stmt("subscription_get", PLATFORM,
                        f"SELECT {SUB_COLS} FROM subscriptions s JOIN plans p ON p.id = s.plan_id WHERE s.tenant_id = :tenant_id")
SUBSCRIPTION_GET_APP = stmt("subscription_get_app", APP,
                            f"SELECT {SUB_COLS} FROM subscriptions s JOIN plans p ON p.id = s.plan_id", tenant=True)
SUBSCRIPTION_UPDATE = stmt("subscription_update", PLATFORM, """
UPDATE subscriptions SET status = COALESCE(CAST(:status AS subscription_status), status), grace_days = COALESCE(:grace_days, grace_days),
  trial_ends_at = COALESCE(:trial_ends_at, trial_ends_at), cancel_at = :cancel_at, plan_id = COALESCE(:plan_id, plan_id)
WHERE tenant_id = :tenant_id RETURNING tenant_id""")
SUBSCRIPTION_ACTIVATE = stmt("subscription_activate", PLATFORM, """
UPDATE subscriptions SET status = 'active', current_period_start = :period_start, current_period_end = :period_end
WHERE tenant_id = :tenant_id RETURNING tenant_id""")
PAYMENT_INSERT = stmt("payment_insert", PLATFORM, """
INSERT INTO payment_records (id, tenant_id, amount_minor, currency, method, reference, period_start, period_end, recorded_by, note)
VALUES (:id, :tenant_id, :amount_minor, :currency, :method, :reference, :period_start, :period_end, :recorded_by, :note)""")
PAYMENTS_LIST = stmt("payments_list", PLATFORM, """
SELECT id, amount_minor, currency, method, reference, period_start, period_end, recorded_by, recorded_at, note
FROM payment_records WHERE tenant_id = :tenant_id ORDER BY recorded_at DESC LIMIT :limit""")
PAYMENTS_LIST_APP = stmt("payments_list_app", APP, """
SELECT id, amount_minor, currency, method, reference, period_start, period_end, recorded_at
FROM payment_records ORDER BY recorded_at DESC LIMIT :limit""", tenant=True)
SUBSCRIPTIONS_TO_PAST_DUE = stmt("subscriptions_to_past_due", PLATFORM, """
UPDATE subscriptions SET status = 'past_due'
WHERE status IN ('active','trialing') AND current_period_end < :now RETURNING tenant_id""")
SUBSCRIPTIONS_TO_PAUSED = stmt("subscriptions_to_paused", PLATFORM, """
UPDATE subscriptions SET status = 'paused'
WHERE status = 'past_due' AND current_period_end + make_interval(days => grace_days) < :now RETURNING tenant_id""")

# ============================================================================ tenant self-service (app role, tenant-scoped)
TENANT_SELF = stmt("tenant_self", APP, """
SELECT t.id, t.slug, t.name, t.status, t.processing_mode, t.kb_version, t.config_version, t.cache_epoch,
       t.index_generation, p.code AS plan_code, p.name AS plan_name, p.monthly_messages, p.max_documents,
       p.max_storage_bytes, p.max_file_bytes, p.rate_limit_rpm, p.max_concurrent_chats
FROM tenants t JOIN plans p ON p.id = t.plan_id""", tenant=True)
MEMBERSHIP_ROLE_APP = stmt("membership_role_app", APP, "SELECT role FROM memberships WHERE user_id = :user_id", tenant=True)
TENANT_VERSIONS_APP = stmt("tenant_versions_app", APP, "SELECT kb_version, config_version, cache_epoch FROM tenants", tenant=True)
TENANT_BUMP_CONFIG_APP = stmt("tenant_bump_config_app", APP,
                              "UPDATE tenants SET config_version = config_version + 1 RETURNING kb_version, config_version, cache_epoch",
                              tenant=True)
TENANT_BUMP_EPOCH_APP = stmt("tenant_bump_epoch_app", APP,
                             "UPDATE tenants SET cache_epoch = cache_epoch + 1 RETURNING kb_version, config_version, cache_epoch",
                             tenant=True)
CONSENT_INSERT_APP = stmt("consent_insert_app", APP, """
INSERT INTO tenant_consents (id, tenant_id, user_id, notice_version, processing_mode, ip, user_agent)
SELECT :id, t.id, :user_id, :notice_version, t.processing_mode, CAST(:ip AS inet), :user_agent FROM tenants t""", tenant=True)
CONSENT_LATEST_APP = stmt("consent_latest_app", APP,
                          "SELECT max(notice_version) FROM tenant_consents", tenant=True)
WIDGET_KEYS_LIST_APP = stmt("widget_keys_list_app", APP, """
SELECT id, public_key, name, allowed_origins, rate_limit_rpm, is_enabled, created_at, revoked_at FROM widget_keys
ORDER BY created_at""", tenant=True)
WIDGET_KEY_INSERT_APP = stmt("widget_key_insert_app", APP, """
INSERT INTO widget_keys (id, tenant_id, public_key, name, allowed_origins) VALUES (:id, app_tenant_id(), :public_key, :name, :allowed_origins)
RETURNING id, public_key, name, allowed_origins, rate_limit_rpm, is_enabled, created_at, revoked_at""", tenant=True)
WIDGET_KEY_UPDATE_APP = stmt("widget_key_update_app", APP, """
UPDATE widget_keys SET name = COALESCE(:name, name), allowed_origins = COALESCE(:allowed_origins, allowed_origins)
WHERE id = :id AND revoked_at IS NULL
RETURNING id, public_key, name, allowed_origins, rate_limit_rpm, is_enabled, created_at, revoked_at""", tenant=True)
WIDGET_KEY_REVOKE_APP = stmt("widget_key_revoke_app", APP, """
UPDATE widget_keys SET is_enabled = false, revoked_at = now() WHERE id = :id AND revoked_at IS NULL RETURNING id""", tenant=True)
USAGE_INSERT_APP = stmt("usage_insert_app", APP, """
INSERT INTO usage_events (tenant_id, request_id, kind, channel, outcome, cache_layer, model_id, provider_id, provider_key_id,
  tokens_in, tokens_cached_in, tokens_out, cost_micros, latency_ms, ttft_ms, timings, reply_lang)
VALUES (app_tenant_id(), :request_id, :kind, :channel, :outcome, :cache_layer, :model_id, :provider_id, :provider_key_id,
  :tokens_in, :tokens_cached_in, :tokens_out, :cost_micros, :latency_ms, :ttft_ms, CAST(:timings AS jsonb), :reply_lang)""", tenant=True)
USAGE_SUMMARY_APP = stmt("usage_summary_app", APP, """
SELECT count(*) AS events, COALESCE(sum(tokens_in), 0) AS tokens_in, COALESCE(sum(tokens_out), 0) AS tokens_out,
       COALESCE(sum(cost_micros), 0) AS cost_micros
FROM usage_events WHERE occurred_at >= :since""", tenant=True)
CHAIN_MODEL_IDS_APP = stmt("chain_model_ids_app", APP, """
SELECT model_id FROM (
  SELECT model_id, position, 0 AS src FROM tenant_model_assignments
  UNION ALL
  SELECT pmp.model_id, pmp.position, 1 AS src FROM plan_model_policies pmp JOIN tenants t ON t.plan_id = pmp.plan_id
  WHERE NOT EXISTS (SELECT 1 FROM tenant_model_assignments)
) x ORDER BY src, position""", tenant=True)

# ============================================================================ gateway role
GW_MODELS = stmt("gw_models", GATEWAY, """
SELECT m.id AS model_id, m.model_name, m.provider_id, m.is_enabled AS model_enabled, p.kind, p.base_url,
       p.connect_timeout_ms, p.first_token_timeout_ms, p.total_timeout_ms, p.request_privacy_options,
       p.trains_on_api_data, p.paid_tier_confirmed, p.is_enabled AS provider_enabled
FROM models m JOIN providers p ON p.id = m.provider_id WHERE m.id = ANY(CAST(:model_ids AS uuid[]))""")
GW_KEYS = stmt("gw_keys", GATEWAY, """
SELECT id, provider_id, ciphertext, nonce, wrapped_dek, kek_id FROM provider_keys
WHERE provider_id = ANY(CAST(:provider_ids AS uuid[])) AND status = 'active' ORDER BY id""")
GW_KEY_BY_ID = stmt("gw_key_by_id", GATEWAY, """
SELECT id, provider_id, ciphertext, nonce, wrapped_dek, kek_id FROM provider_keys WHERE id = :id""")
GW_KEYS_ALL = stmt("gw_keys_all", GATEWAY,
                   "SELECT id, provider_id, ciphertext, nonce, wrapped_dek, kek_id FROM provider_keys ORDER BY id")
GW_PRICES = stmt("gw_prices", GATEWAY, """
SELECT DISTINCT ON (model_id) model_id, input_micros_per_mtok, cached_input_micros_per_mtok, output_micros_per_mtok
FROM model_prices WHERE model_id = ANY(CAST(:model_ids AS uuid[])) AND effective_from <= now()
ORDER BY model_id, effective_from DESC""")
GW_KEY_TOUCH = stmt("gw_key_touch", GATEWAY, "UPDATE provider_keys SET last_used_at = now() WHERE id = :id")

# ============================================================================ ledger & balance (platform)
LEDGER_SPEND = stmt("ledger_spend", PLATFORM, """
SELECT COALESCE(sum(cost_micros), 0) AS spend_micros, count(*) AS requests
FROM usage_events WHERE provider_key_id = :key_id AND occurred_at >= :since""")
LEDGER_DAILY = stmt("ledger_daily", PLATFORM, """
SELECT CAST(date_trunc('day', occurred_at) AS date) AS day, COALESCE(sum(cost_micros), 0) AS spend_micros
FROM usage_events WHERE provider_key_id = :key_id AND occurred_at >= :since GROUP BY 1 ORDER BY 1""")
BALANCE_SNAPSHOT_INSERT = stmt("balance_snapshot_insert", PLATFORM, """
INSERT INTO provider_balance_snapshots (provider_key_id, source, balance_micros, spend_micros)
VALUES (:provider_key_id, :source, :balance_micros, :spend_micros)""")
PLATFORM_USAGE_OVERVIEW = stmt("platform_usage_overview", PLATFORM, """
SELECT count(*) AS requests, COALESCE(sum(cost_micros), 0) AS cost_micros,
       count(*) FILTER (WHERE outcome IN ('error','truncated')) AS errors,
       percentile_cont(0.5) WITHIN GROUP (ORDER BY latency_ms) AS p50_ms,
       percentile_cont(0.95) WITHIN GROUP (ORDER BY latency_ms) AS p95_ms
FROM usage_events WHERE occurred_at >= :since""")

# ============================================================================ health
HEALTH = stmt("health", APP, "SELECT 1")

# Phase 2 and 3 statements live in their own modules; importing them registers them in the same checked registry.
from . import queries_cache, queries_export, queries_ingest, queries_platform, queries_rag, queries_widget  # noqa: E402,F401,I001
