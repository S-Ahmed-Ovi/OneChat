"""Phase 4 statements: FAQ management, cache thresholds, daily cache metrics."""
from __future__ import annotations

from .sql import APP, PLATFORM, stmt

FAQ_COLS = """id, question_bn, question_en, answer_bn, answer_en, aliases, translated_from, is_enabled, source, sort_order,
created_at, updated_at"""
FAQS_ALL_APP = stmt("faqs_all_app", APP, f"SELECT {FAQ_COLS} FROM faqs ORDER BY sort_order, created_at", tenant=True)
FAQ_GET_APP = stmt("faq_get_app", APP, f"SELECT {FAQ_COLS} FROM faqs WHERE id = :id", tenant=True)
FAQ_CREATE_APP = stmt("faq_create_app", APP, f"""
INSERT INTO faqs (id, tenant_id, question_bn, question_en, answer_bn, answer_en, aliases, translated_from, is_enabled, source,
                  content_hash, sort_order, created_by)
VALUES (:id, app_tenant_id(), :question_bn, :question_en, :answer_bn, :answer_en, :aliases, :translated_from, :is_enabled,
        :source, :content_hash, :sort_order, :created_by)
RETURNING {FAQ_COLS}""", tenant=True)
FAQ_UPDATE_APP = stmt("faq_update_app", APP, f"""
UPDATE faqs SET question_bn = :question_bn, question_en = :question_en, answer_bn = :answer_bn, answer_en = :answer_en,
       aliases = :aliases, translated_from = :translated_from, is_enabled = :is_enabled, content_hash = :content_hash,
       sort_order = :sort_order
WHERE id = :id RETURNING {FAQ_COLS}""", tenant=True)
FAQ_DELETE_APP = stmt("faq_delete_app", APP, "DELETE FROM faqs WHERE id = :id RETURNING id", tenant=True)
FAQ_BY_HASH_APP = stmt("faq_by_hash_app", APP, "SELECT id FROM faqs WHERE content_hash = :content_hash", tenant=True)

CACHE_THRESHOLDS_APP = stmt("cache_thresholds_app", APP, """
SELECT ep.model_name, ep.cache_tau_faq, ep.cache_tau_l2, p.answer_cache_ttl_s
FROM tenants t JOIN plans p ON p.id = t.plan_id
LEFT JOIN embedding_profiles ep ON ep.id = COALESCE(t.index_embedding_profile_id, t.embedding_profile_id)""", tenant=True)
PROFILE_SET_CACHE_TAUS = stmt("profile_set_cache_taus", PLATFORM, """
UPDATE embedding_profiles SET cache_tau_faq = :tau_faq, cache_tau_l2 = :tau_l2 WHERE id = :id
RETURNING id, cache_tau_faq, cache_tau_l2""")

ACTIVE_TENANT_IDS = stmt("active_tenant_ids", PLATFORM, "SELECT id FROM tenants WHERE status = 'active' ORDER BY id")
USAGE_DAILY_CACHE_UPSERT = stmt("usage_daily_cache_upsert", PLATFORM, """
INSERT INTO usage_daily (tenant_id, day, questions, fallbacks, cache_l0, cache_l1, cache_l2, cache_l3, cache_lookups,
                         saved_tokens, saved_cost_micros)
VALUES (:tenant_id, :day, :questions, :fallbacks, :cache_l0, :cache_l1, :cache_l2, :cache_l3, :cache_lookups,
        :saved_tokens, :saved_cost_micros)
ON CONFLICT (tenant_id, day) DO UPDATE SET
  questions = EXCLUDED.questions, fallbacks = EXCLUDED.fallbacks, cache_l0 = EXCLUDED.cache_l0, cache_l1 = EXCLUDED.cache_l1,
  cache_l2 = EXCLUDED.cache_l2, cache_l3 = EXCLUDED.cache_l3, cache_lookups = EXCLUDED.cache_lookups,
  saved_tokens = EXCLUDED.saved_tokens, saved_cost_micros = EXCLUDED.saved_cost_micros""")
USAGE_DAILY_CACHE_APP = stmt("usage_daily_cache_app", APP, """
SELECT day, questions, fallbacks, cache_l0, cache_l1, cache_l2, cache_l3, cache_lookups, saved_tokens, saved_cost_micros
FROM usage_daily WHERE day >= :since ORDER BY day""", tenant=True)
