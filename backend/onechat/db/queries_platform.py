"""Phase 6 statements: platform analytics, searchable tenant and user tables, the tenant detail summary.

All run as onechat_platform (BYPASSRLS): these are the only cross-workspace reads, and only platform-admin routes use them.
"""
from __future__ import annotations

from .sql import PLATFORM, stmt

TENANT_STATUS_COUNTS = stmt("tenant_status_counts", PLATFORM, """
SELECT status::text AS status, count(*) AS n FROM tenants WHERE deleted_at IS NULL GROUP BY 1""")

TENANTS_SEARCH = stmt("tenants_search", PLATFORM, """
SELECT t.id, t.slug, t.name, t.status::text AS status, t.status_reason, p.code AS plan_code, p.name AS plan_name,
       t.processing_mode, t.created_at, t.approved_at, t.provisioned_at,
       s.status::text AS subscription_status, s.current_period_end,
       (SELECT u.email FROM memberships m JOIN users u ON u.id = m.user_id
         WHERE m.tenant_id = t.id AND m.role = 'tenant_admin' ORDER BY m.created_at LIMIT 1) AS owner_email,
       (SELECT count(*) FROM messages msg WHERE msg.tenant_id = t.id AND msg.role = 'assistant'
         AND msg.created_at >= now() - interval '30 days') AS messages_30d,
       (SELECT max(msg.created_at) FROM messages msg WHERE msg.tenant_id = t.id AND msg.role = 'assistant') AS last_message_at
FROM tenants t JOIN plans p ON p.id = t.plan_id LEFT JOIN subscriptions s ON s.tenant_id = t.id
WHERE t.deleted_at IS NULL
  AND (CAST(:status AS text) IS NULL OR t.status::text = CAST(:status AS text))
  AND (CAST(:plan AS text) IS NULL OR p.code = CAST(:plan AS text))
  AND (CAST(:q AS text) IS NULL OR t.name ILIKE '%' || CAST(:q AS text) || '%' OR t.slug ILIKE '%' || CAST(:q AS text) || '%'
       OR EXISTS (SELECT 1 FROM memberships m JOIN users u ON u.id = m.user_id
                  WHERE m.tenant_id = t.id AND u.email ILIKE '%' || CAST(:q AS text) || '%'))
  AND (CAST(:before AS timestamptz) IS NULL OR t.created_at < CAST(:before AS timestamptz))
ORDER BY CASE WHEN t.status = 'pending' THEN 0 ELSE 1 END, t.created_at DESC
LIMIT :limit""")

TENANT_USAGE_SUMMARY = stmt("tenant_usage_summary", PLATFORM, """
SELECT (SELECT count(*) FROM documents d WHERE d.tenant_id = :tenant_id AND d.status <> 'deleting') AS documents,
       (SELECT COALESCE(sum(d.size_bytes), 0) FROM documents d WHERE d.tenant_id = :tenant_id) AS storage_bytes,
       (SELECT count(*) FROM web_sources w WHERE w.tenant_id = :tenant_id) AS web_sources,
       (SELECT count(*) FROM faqs f WHERE f.tenant_id = :tenant_id) AS faqs,
       (SELECT count(*) FROM memberships m WHERE m.tenant_id = :tenant_id) AS members,
       (SELECT count(*) FROM messages m WHERE m.tenant_id = :tenant_id AND m.role = 'assistant'
          AND m.created_at >= date_trunc('month', now())) AS messages_this_month,
       (SELECT max(m.created_at) FROM messages m WHERE m.tenant_id = :tenant_id) AS last_message_at,
       (SELECT COALESCE(sum(e.cost_micros), 0) FROM usage_events e WHERE e.tenant_id = :tenant_id
          AND e.occurred_at >= date_trunc('month', now())) AS cost_micros_this_month""")

PUBLIC_PLANS = stmt("public_plans", PLATFORM, """
SELECT code, name, monthly_messages, max_documents, max_storage_bytes, max_web_sources, max_concurrent_chats,
       allows_private_processing, price_minor, currency
FROM plans WHERE is_public ORDER BY monthly_messages, code""")

USERS_SEARCH = stmt("users_search", PLATFORM, """
SELECT u.id, u.email, u.full_name, u.is_platform_admin, u.status::text AS status, u.must_change_password, u.created_at, u.last_login_at,
       COALESCE((SELECT json_agg(json_build_object('tenant_id', t.id, 'name', t.name, 'role', m.role) ORDER BY t.name)
                 FROM memberships m JOIN tenants t ON t.id = m.tenant_id WHERE m.user_id = u.id AND t.deleted_at IS NULL), '[]') AS workspaces
FROM users u
WHERE (CAST(:q AS text) IS NULL OR u.email ILIKE '%' || CAST(:q AS text) || '%' OR u.full_name ILIKE '%' || CAST(:q AS text) || '%')
  AND (CAST(:status AS text) IS NULL OR u.status::text = CAST(:status AS text))
  AND (CAST(:admins AS boolean) IS NULL OR u.is_platform_admin = CAST(:admins AS boolean))
  AND (CAST(:before AS timestamptz) IS NULL OR u.created_at < CAST(:before AS timestamptz))
ORDER BY u.created_at DESC LIMIT :limit""")

# ---------------------------------------------------------------------------- platform analytics
PLATFORM_MESSAGES_DAILY = stmt("platform_messages_daily", PLATFORM, """
SELECT date_trunc('day', created_at)::date AS day,
       count(*) AS answers,
       count(*) FILTER (WHERE outcome = 'answered') AS answered,
       count(*) FILTER (WHERE outcome IN ('error','truncated')) AS errors,
       count(*) FILTER (WHERE outcome IN ('over_quota','busy')) AS limited,
       count(*) FILTER (WHERE cache_layer IS NOT NULL) AS cache_hits,
       count(DISTINCT tenant_id) AS active_tenants,
       percentile_disc(0.5) WITHIN GROUP (ORDER BY latency_ms) AS p50_ms,
       percentile_disc(0.95) WITHIN GROUP (ORDER BY latency_ms) AS p95_ms
FROM messages
WHERE role = 'assistant' AND created_at >= :since AND (channel = :channel OR CAST(:channel AS text) = 'all')
GROUP BY 1 ORDER BY 1""")

PLATFORM_COST_DAILY = stmt("platform_cost_daily", PLATFORM, """
SELECT date_trunc('day', occurred_at)::date AS day, COALESCE(sum(cost_micros), 0)::bigint AS cost_micros,
       count(*) FILTER (WHERE kind = 'chat') AS llm_calls,
       count(*) FILTER (WHERE kind = 'chat' AND outcome IN ('error','truncated')) AS llm_errors
FROM usage_events WHERE occurred_at >= :since GROUP BY 1 ORDER BY 1""")

PLATFORM_BY_PROVIDER = stmt("platform_by_provider", PLATFORM, """
SELECT p.id AS provider_id, p.name, p.kind,
       count(e.*) AS calls, count(e.*) FILTER (WHERE e.outcome IN ('error','truncated')) AS errors,
       COALESCE(sum(e.cost_micros), 0)::bigint AS cost_micros,
       COALESCE(sum(e.tokens_in), 0)::bigint AS tokens_in, COALESCE(sum(e.tokens_out), 0)::bigint AS tokens_out,
       percentile_disc(0.95) WITHIN GROUP (ORDER BY e.latency_ms) AS p95_ms
FROM providers p LEFT JOIN usage_events e ON e.provider_id = p.id AND e.occurred_at >= :since
GROUP BY p.id, p.name, p.kind ORDER BY cost_micros DESC, p.name""")

PLATFORM_TOP_TENANTS = stmt("platform_top_tenants", PLATFORM, """
WITH m AS (
  SELECT tenant_id, count(*) AS answers, count(*) FILTER (WHERE outcome = 'answered') AS answered,
         count(*) FILTER (WHERE cache_layer IS NOT NULL) AS cache_hits
  FROM messages WHERE role = 'assistant' AND created_at >= :since GROUP BY tenant_id),
c AS (SELECT tenant_id, COALESCE(sum(cost_micros), 0)::bigint AS cost_micros FROM usage_events
      WHERE occurred_at >= :since GROUP BY tenant_id)
SELECT t.id, t.name, t.slug, t.status::text AS status, p.code AS plan_code, p.monthly_messages,
       COALESCE(m.answers, 0) AS answers, COALESCE(m.answered, 0) AS answered, COALESCE(m.cache_hits, 0) AS cache_hits,
       COALESCE(c.cost_micros, 0) AS cost_micros
FROM tenants t JOIN plans p ON p.id = t.plan_id LEFT JOIN m ON m.tenant_id = t.id LEFT JOIN c ON c.tenant_id = t.id
WHERE t.deleted_at IS NULL AND (m.answers IS NOT NULL OR c.cost_micros IS NOT NULL)
ORDER BY COALESCE(c.cost_micros, 0) DESC, COALESCE(m.answers, 0) DESC LIMIT :limit""")

PLATFORM_SIGNUPS_DAILY = stmt("platform_signups_daily", PLATFORM, """
SELECT date_trunc('day', created_at)::date AS day, count(*) AS signups FROM tenants
WHERE created_at >= :since GROUP BY 1 ORDER BY 1""")

# ---------------------------------------------------------------------------- monitoring (scraped by /metrics)
JOBS_RECENT_COUNTS = stmt("jobs_recent_counts", PLATFORM, """
SELECT kind, status::text AS status, count(*) AS n FROM ingestion_jobs
WHERE created_at >= now() - interval '24 hours' GROUP BY 1, 2""")
JOBS_STUCK = stmt("jobs_stuck", PLATFORM, """
SELECT count(*) FROM ingestion_jobs WHERE status = 'running' AND started_at < now() - interval '2 hours'""")
