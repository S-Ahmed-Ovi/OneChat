"""Phase 5 statements: public widget access, settings versions, analytics."""
from __future__ import annotations

from .sql import APP, PLATFORM, stmt

# ============================================================================ widget (public)
WIDGET_KEY_BY_PUBLIC = stmt("widget_key_by_public", PLATFORM, """
SELECT wk.id, wk.tenant_id, wk.allowed_origins, wk.rate_limit_rpm, wk.is_enabled, wk.revoked_at, t.status AS tenant_status,
       p.rate_limit_rpm AS plan_rpm, p.max_concurrent_chats, p.monthly_messages, p.code AS plan_code
FROM widget_keys wk JOIN tenants t ON t.id = wk.tenant_id JOIN plans p ON p.id = t.plan_id
WHERE wk.public_key = :public_key""")
WIDGET_CONVERSATION_INSERT_APP = stmt("widget_conversation_insert_app", APP, """
INSERT INTO conversations (id, tenant_id, channel, widget_key_id, visitor_hash, reply_lang)
VALUES (:id, app_tenant_id(), 'widget', :widget_key_id, :visitor_hash, :reply_lang) RETURNING id""", tenant=True)
WIDGET_CONVERSATION_GET_APP = stmt("widget_conversation_get_app", APP, """
SELECT id, visitor_hash FROM conversations WHERE id = :id AND channel = 'widget'""", tenant=True)
MESSAGE_INSERT_FULL_APP = stmt("message_insert_full_app", APP, """
INSERT INTO messages (id, tenant_id, conversation_id, role, content, detected_lang, reply_lang, intent, outcome, cache_layer,
                      sources, latency_ms, first_token_ms, tokens_in, tokens_out, cost_micros, channel)
VALUES (:id, app_tenant_id(), :conversation_id, :role, :content, :detected_lang, :reply_lang, :intent, :outcome, :cache_layer,
        CAST(:sources AS jsonb), :latency_ms, :first_token_ms, :tokens_in, :tokens_out, :cost_micros, :channel)
RETURNING id""", tenant=True)
WIDGET_MESSAGE_FEEDBACK_APP = stmt("widget_message_feedback_app", APP, """
UPDATE messages m SET feedback = :feedback, feedback_note = :note
FROM conversations c
WHERE m.id = :id AND m.role = 'assistant' AND c.id = m.conversation_id AND c.id = :conversation_id AND c.channel = 'widget'
RETURNING m.id""", tenant=True)

# ============================================================================ settings versions (app role)
SETTINGS_NEXT_APP = stmt("settings_next_app", APP, """
SELECT COALESCE(max(version), 0) + 1 FROM tenant_settings""", tenant=True)
SETTINGS_DEACTIVATE_APP = stmt("settings_deactivate_app", APP, """
UPDATE tenant_settings SET is_active = false WHERE is_active""", tenant=True)
SETTINGS_INSERT_ACTIVE_APP = stmt("settings_insert_active_app", APP, """
INSERT INTO tenant_settings (tenant_id, version, data, is_active, created_by)
VALUES (app_tenant_id(), :version, CAST(:data AS jsonb), true, :created_by) RETURNING version, created_at""", tenant=True)
SETTINGS_HISTORY_APP = stmt("settings_history_app", APP, """
SELECT version, is_active, created_by, created_at FROM tenant_settings ORDER BY version DESC LIMIT 20""", tenant=True)

# ============================================================================ analytics (app role)
ANALYTICS_DAILY_APP = stmt("analytics_daily_app", APP, """
SELECT date_trunc('day', created_at)::date AS day,
       count(*) AS answers,
       count(*) FILTER (WHERE outcome = 'answered') AS answered,
       count(*) FILTER (WHERE outcome IN ('out_of_scope','no_answer')) AS unanswered,
       count(*) FILTER (WHERE outcome IN ('error','truncated','over_quota','busy')) AS errors,
       count(*) FILTER (WHERE cache_layer IS NOT NULL) AS cache_hits,
       percentile_disc(0.5) WITHIN GROUP (ORDER BY latency_ms) AS p50_ms,
       percentile_disc(0.95) WITHIN GROUP (ORDER BY latency_ms) AS p95_ms,
       percentile_disc(0.95) WITHIN GROUP (ORDER BY first_token_ms) AS p95_first_ms,
       COALESCE(sum(tokens_in + tokens_out), 0)::bigint AS tokens,
       COALESCE(sum(cost_micros), 0)::bigint AS cost_micros,
       count(*) FILTER (WHERE feedback = 1) AS thumbs_up,
       count(*) FILTER (WHERE feedback = -1) AS thumbs_down
FROM messages
WHERE role = 'assistant' AND created_at >= :since AND (channel = :channel OR CAST(:channel AS text) = 'all')
GROUP BY 1 ORDER BY 1""", tenant=True)
ANALYTICS_LATENCY_APP = stmt("analytics_latency_app", APP, """
SELECT percentile_disc(0.5) WITHIN GROUP (ORDER BY latency_ms) FILTER (WHERE cache_layer IS NULL) AS live_p50,
       percentile_disc(0.95) WITHIN GROUP (ORDER BY latency_ms) FILTER (WHERE cache_layer IS NULL) AS live_p95,
       percentile_disc(0.5) WITHIN GROUP (ORDER BY latency_ms) FILTER (WHERE cache_layer IS NOT NULL) AS cached_p50,
       percentile_disc(0.95) WITHIN GROUP (ORDER BY latency_ms) FILTER (WHERE cache_layer IS NOT NULL) AS cached_p95,
       percentile_disc(0.95) WITHIN GROUP (ORDER BY first_token_ms) FILTER (WHERE cache_layer IS NULL) AS first_p95
FROM messages
WHERE role = 'assistant' AND created_at >= :since AND (channel = :channel OR CAST(:channel AS text) = 'all')""", tenant=True)
ANALYTICS_TOP_QUESTIONS_APP = stmt("analytics_top_questions_app", APP, """
SELECT lower(regexp_replace(btrim(content), '\\s+', ' ', 'g')) AS question, count(*) AS n,
       max(created_at) AS last_asked, mode() WITHIN GROUP (ORDER BY outcome) AS usual_outcome
FROM messages
WHERE role = 'user' AND created_at >= :since AND (channel = :channel OR CAST(:channel AS text) = 'all')
GROUP BY 1 ORDER BY n DESC, last_asked DESC LIMIT :limit""", tenant=True)
ANALYTICS_UNANSWERED_APP = stmt("analytics_unanswered_app", APP, """
SELECT lower(regexp_replace(btrim(content), '\\s+', ' ', 'g')) AS question, count(*) AS n, max(created_at) AS last_asked,
       mode() WITHIN GROUP (ORDER BY outcome) AS outcome, mode() WITHIN GROUP (ORDER BY reply_lang) AS lang
FROM messages
WHERE role = 'user' AND outcome IN ('out_of_scope','no_answer') AND created_at >= :since
  AND (channel = :channel OR CAST(:channel AS text) = 'all')
GROUP BY 1 ORDER BY n DESC, last_asked DESC LIMIT :limit""", tenant=True)
ANALYTICS_LANGS_APP = stmt("analytics_langs_app", APP, """
SELECT COALESCE(reply_lang, 'unknown') AS lang, count(*) AS n FROM messages
WHERE role = 'assistant' AND created_at >= :since AND (channel = :channel OR CAST(:channel AS text) = 'all')
GROUP BY 1 ORDER BY n DESC""", tenant=True)
WIDGET_KEY_STATE = stmt("widget_key_state", PLATFORM, """
SELECT wk.id, wk.tenant_id, wk.allowed_origins, wk.rate_limit_rpm, wk.is_enabled, wk.revoked_at, t.status AS tenant_status,
       p.rate_limit_rpm AS plan_rpm, p.max_concurrent_chats, p.monthly_messages, p.code AS plan_code
FROM widget_keys wk JOIN tenants t ON t.id = wk.tenant_id JOIN plans p ON p.id = t.plan_id
WHERE wk.id = :id""")
ANSWERS_SINCE_APP = stmt("answers_since_app", APP, """
SELECT count(*) AS answers, count(*) FILTER (WHERE cache_layer IS NOT NULL) AS cache_hits
FROM messages WHERE role = 'assistant' AND created_at >= :since""", tenant=True)
