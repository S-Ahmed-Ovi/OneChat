"""Phase 7: workspace data export. One statement per exported table, run as onechat_app under RLS, so an export
can only ever contain the requesting workspace's rows. Operational and billing-internal tables are left out
(ingestion_jobs, usage_events, usage_daily, tenant_model_assignments: they name models and model cost)."""
from __future__ import annotations

from .sql import APP, stmt

EXPORT_TABLES = ("tenant_settings", "memberships", "faqs", "glossary_terms", "entity_patterns", "documents",
                 "web_sources", "web_pages", "widget_keys", "conversations", "messages", "eval_questions", "eval_runs",
                 "tenant_consents", "subscriptions", "payment_records", "audit_log")

EXPORT = {
    "tenant_settings": stmt("export_tenant_settings", APP, "SELECT * FROM tenant_settings ORDER BY version", tenant=True),
    "memberships": stmt("export_memberships", APP, """
SELECT m.user_id, u.email, u.full_name, m.role, m.created_at FROM memberships m JOIN users u ON u.id = m.user_id
ORDER BY m.created_at""", tenant=True),
    "faqs": stmt("export_faqs", APP, "SELECT * FROM faqs ORDER BY sort_order, created_at", tenant=True),
    "glossary_terms": stmt("export_glossary_terms", APP, "SELECT * FROM glossary_terms ORDER BY canonical", tenant=True),
    "entity_patterns": stmt("export_entity_patterns", APP, "SELECT * FROM entity_patterns ORDER BY name", tenant=True),
    "documents": stmt("export_documents", APP, "SELECT * FROM documents ORDER BY created_at", tenant=True),
    "web_sources": stmt("export_web_sources", APP, "SELECT * FROM web_sources ORDER BY created_at", tenant=True),
    "web_pages": stmt("export_web_pages", APP, "SELECT * FROM web_pages ORDER BY url", tenant=True),
    "widget_keys": stmt("export_widget_keys", APP, "SELECT * FROM widget_keys ORDER BY created_at", tenant=True),
    "conversations": stmt("export_conversations", APP, "SELECT * FROM conversations ORDER BY started_at", tenant=True),
    "messages": stmt("export_messages", APP, "SELECT * FROM messages ORDER BY created_at", tenant=True),
    "eval_questions": stmt("export_eval_questions", APP, "SELECT * FROM eval_questions ORDER BY created_at", tenant=True),
    "eval_runs": stmt("export_eval_runs", APP, "SELECT * FROM eval_runs ORDER BY started_at", tenant=True),
    "tenant_consents": stmt("export_tenant_consents", APP, "SELECT * FROM tenant_consents ORDER BY accepted_at", tenant=True),
    "subscriptions": stmt("export_subscriptions", APP, "SELECT * FROM subscriptions", tenant=True),
    "payment_records": stmt("export_payment_records", APP, "SELECT * FROM payment_records ORDER BY recorded_at", tenant=True),
    "audit_log": stmt("export_audit_log", APP, "SELECT * FROM audit_log ORDER BY id", tenant=True),
}
