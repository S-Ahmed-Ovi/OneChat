"""Phase 2 statements: tenant RAG configuration, glossary, entity patterns, documents (seeding),
evaluation, playground conversations. Same rules as queries.py (onechat/db/sql.py)."""
from __future__ import annotations

from .sql import APP, PLATFORM, stmt

# ============================================================================ tenant RAG configuration (app role)
RAG_TENANT_APP = stmt("rag_tenant_app", APP, """
SELECT t.id, t.slug, t.name, t.status, t.kb_version, t.config_version, t.cache_epoch, t.index_generation,
       t.processing_mode, p.code AS plan_code, p.reranker_mode,
       ep.id AS profile_id, ep.name AS profile_name, ep.backend AS profile_backend, ep.provider_id AS profile_provider_id,
       ep.base_url AS profile_base_url, ep.model_name AS profile_model, ep.dimension AS profile_dimension,
       ep.max_input_tokens AS profile_max_input_tokens, ep.query_prefix, ep.passage_prefix, ep.normalize AS profile_normalize,
       ep.gate_tau_low, ep.gate_tau_high, ep.gate_calibrated_at,
       pr.base_url AS provider_base_url, pr.kind AS provider_kind
FROM tenants t
JOIN plans p ON p.id = t.plan_id
LEFT JOIN embedding_profiles ep ON ep.id = COALESCE(t.index_embedding_profile_id, t.embedding_profile_id)
LEFT JOIN providers pr ON pr.id = ep.provider_id""", tenant=True)
SETTINGS_ACTIVE_APP = stmt("settings_active_app", APP,
                           "SELECT version, data FROM tenant_settings WHERE is_active", tenant=True)
TENANT_BUMP_KB_APP = stmt("tenant_bump_kb_app", APP,
                          "UPDATE tenants SET kb_version = kb_version + 1 RETURNING kb_version, config_version, cache_epoch",
                          tenant=True)

# ============================================================================ glossary & entity patterns (app role)
GLOSSARY_COLS = "id, canonical, variants_en, variants_roman, variants_bn, expand_bn, expand_en, in_scope, created_at, updated_at"
GLOSSARY_LIST_APP = stmt("glossary_list_app", APP, f"SELECT {GLOSSARY_COLS} FROM glossary_terms ORDER BY canonical", tenant=True)
GLOSSARY_UPSERT_APP = stmt("glossary_upsert_app", APP, f"""
INSERT INTO glossary_terms (tenant_id, canonical, variants_en, variants_roman, variants_bn, expand_bn, expand_en, in_scope)
VALUES (app_tenant_id(), :canonical, :variants_en, :variants_roman, :variants_bn, :expand_bn, :expand_en, :in_scope)
ON CONFLICT (tenant_id, canonical) DO UPDATE SET
  variants_en = EXCLUDED.variants_en, variants_roman = EXCLUDED.variants_roman, variants_bn = EXCLUDED.variants_bn,
  expand_bn = EXCLUDED.expand_bn, expand_en = EXCLUDED.expand_en, in_scope = EXCLUDED.in_scope
RETURNING {GLOSSARY_COLS}""", tenant=True)
GLOSSARY_DELETE_APP = stmt("glossary_delete_app", APP, "DELETE FROM glossary_terms WHERE id = :id RETURNING id", tenant=True)

PATTERN_COLS = "id, name, kind, pattern, keywords, normalize, mode, boost, is_enabled, created_at"
PATTERNS_LIST_APP = stmt("patterns_list_app", APP, f"SELECT {PATTERN_COLS} FROM entity_patterns ORDER BY name", tenant=True)
PATTERN_UPSERT_APP = stmt("pattern_upsert_app", APP, f"""
INSERT INTO entity_patterns (tenant_id, name, kind, pattern, keywords, normalize, mode, boost, is_enabled)
VALUES (app_tenant_id(), :name, :kind, :pattern, :keywords, :normalize, :mode, :boost, :is_enabled)
ON CONFLICT (tenant_id, name) DO UPDATE SET
  kind = EXCLUDED.kind, pattern = EXCLUDED.pattern, keywords = EXCLUDED.keywords, normalize = EXCLUDED.normalize,
  mode = EXCLUDED.mode, boost = EXCLUDED.boost, is_enabled = EXCLUDED.is_enabled
RETURNING {PATTERN_COLS}""", tenant=True)
PATTERN_DELETE_APP = stmt("pattern_delete_app", APP, "DELETE FROM entity_patterns WHERE id = :id RETURNING id", tenant=True)

# ============================================================================ documents & FAQ (seeding; Phase 3 adds uploads)
DOCUMENT_BY_SHA_APP = stmt("document_by_sha_app", APP,
                           "SELECT id, title, status FROM documents WHERE sha256 = :sha256 AND deleted_at IS NULL", tenant=True)
DOCUMENT_INSERT_APP = stmt("document_insert_app", APP, """
INSERT INTO documents (id, tenant_id, title, source_type, original_filename, detected_type, size_bytes, sha256, storage_key,
                       status, created_by)
VALUES (:id, app_tenant_id(), :title, :source_type, :original_filename, :detected_type, :size_bytes, :sha256, :storage_key,
        'indexing', :created_by)
RETURNING id""", tenant=True)
DOCUMENT_READY_APP = stmt("document_ready_app", APP, """
UPDATE documents SET status = 'ready', progress = 100, status_reason = NULL, chunk_count = :chunk_count,
       token_count = :token_count, page_count = :page_count, languages = :languages,
       indexed_generation = :generation, indexed_kb_version = :kb_version
WHERE id = :id RETURNING id""", tenant=True)
DOCUMENT_FAILED_APP = stmt("document_failed_app", APP,
                           "UPDATE documents SET status = 'failed', status_reason = :reason WHERE id = :id RETURNING id",
                           tenant=True)
DOCUMENTS_LIST_APP = stmt("documents_list_app", APP, """
SELECT id, title, source_type, original_filename, detected_type, size_bytes, status, status_reason, progress,
       chunk_count, token_count, page_count, languages, indexed_generation, created_at, updated_at
FROM documents WHERE deleted_at IS NULL ORDER BY created_at DESC""", tenant=True)
FAQ_INSERT_APP = stmt("faq_insert_app", APP, """
INSERT INTO faqs (tenant_id, question_bn, question_en, answer_bn, answer_en, aliases, source, content_hash, sort_order)
VALUES (app_tenant_id(), :question_bn, :question_en, :answer_bn, :answer_en, :aliases, :source, :content_hash, :sort_order)
RETURNING id""", tenant=True)
FAQS_LIST_APP = stmt("faqs_list_app", APP, """
SELECT id, question_bn, question_en, answer_bn, answer_en, aliases, is_enabled, sort_order
FROM faqs WHERE is_enabled ORDER BY sort_order, created_at""", tenant=True)

# ============================================================================ evaluation
EVAL_Q_DELETE_ALL_APP = stmt("eval_q_delete_all_app", APP, "DELETE FROM eval_questions", tenant=True)
EVAL_Q_INSERT_APP = stmt("eval_q_insert_app", APP, """
INSERT INTO eval_questions (tenant_id, question, lang, category, expected_doc_ids, expected_sections, expected_facts,
                            must_refuse, previous_turn)
VALUES (app_tenant_id(), :question, :lang, :category, CAST(:expected_doc_ids AS uuid[]), :expected_sections,
        CAST(:expected_facts AS jsonb), :must_refuse, :previous_turn)""", tenant=True)
EVAL_Q_LIST_APP = stmt("eval_q_list_app", APP, """
SELECT id, question, lang, category, expected_doc_ids, expected_sections, expected_facts, must_refuse, previous_turn
FROM eval_questions ORDER BY created_at, id""", tenant=True)
EVAL_RUN_INSERT_APP = stmt("eval_run_insert_app", APP, """
INSERT INTO eval_runs (tenant_id, finished_at, config, metrics, per_question)
VALUES (app_tenant_id(), now(), CAST(:config AS jsonb), CAST(:metrics AS jsonb), CAST(:per_question AS jsonb))
RETURNING id, started_at""", tenant=True)
EVAL_RUNS_LIST_APP = stmt("eval_runs_list_app", APP, """
SELECT id, started_at, finished_at, config, metrics FROM eval_runs ORDER BY started_at DESC LIMIT :limit""", tenant=True)

# ============================================================================ playground conversations
CONVERSATION_INSERT_APP = stmt("conversation_insert_app", APP, """
INSERT INTO conversations (id, tenant_id, channel, reply_lang) VALUES (:id, app_tenant_id(), :channel, :reply_lang)
RETURNING id""", tenant=True)
CONVERSATION_TOUCH_APP = stmt("conversation_touch_app", APP, """
UPDATE conversations SET last_message_at = now(), reply_lang = :reply_lang WHERE id = :id RETURNING id""", tenant=True)
MESSAGES_RECENT_APP = stmt("messages_recent_app", APP, """
SELECT role, content, reply_lang, created_at FROM messages WHERE conversation_id = :conversation_id
ORDER BY created_at DESC LIMIT :limit""", tenant=True)
MESSAGE_INSERT_APP = stmt("message_insert_app", APP, """
INSERT INTO messages (id, tenant_id, conversation_id, role, content, detected_lang, reply_lang, intent, outcome, cache_layer, sources)
VALUES (:id, app_tenant_id(), :conversation_id, :role, :content, :detected_lang, :reply_lang, :intent, :outcome, :cache_layer,
        CAST(:sources AS jsonb))
RETURNING id, created_at""", tenant=True)
MESSAGE_FEEDBACK_APP = stmt("message_feedback_app", APP, """
UPDATE messages SET feedback = :feedback, feedback_note = :note WHERE id = :id AND role = 'assistant' RETURNING id""", tenant=True)

# ============================================================================ platform
TENANT_BY_SLUG = stmt("tenant_by_slug", PLATFORM, "SELECT id, slug, name, status FROM tenants WHERE slug = :slug")
PROFILE_SET_GATE = stmt("profile_set_gate", PLATFORM, """
UPDATE embedding_profiles SET gate_tau_low = :tau_low, gate_tau_high = :tau_high, gate_calibrated_at = now(),
       gate_report = CAST(:report AS jsonb)
WHERE id = :id RETURNING id, gate_tau_low, gate_tau_high, gate_calibrated_at""")
SETTINGS_MERGE_ACTIVE_APP = stmt("settings_merge_active_app", APP, """
UPDATE tenant_settings SET data = data || CAST(:data AS jsonb) WHERE is_active RETURNING version""", tenant=True)
PROFILE_BY_NAME = stmt("profile_by_name", PLATFORM, """
SELECT ep.id AS profile_id, ep.name AS profile_name, ep.backend AS profile_backend, ep.provider_id AS profile_provider_id,
       ep.base_url AS profile_base_url, ep.model_name AS profile_model, ep.dimension AS profile_dimension,
       ep.max_input_tokens AS profile_max_input_tokens, ep.query_prefix, ep.passage_prefix, ep.normalize AS profile_normalize,
       ep.gate_tau_low, ep.gate_tau_high, ep.gate_calibrated_at, pr.base_url AS provider_base_url, pr.kind AS provider_kind
FROM embedding_profiles ep LEFT JOIN providers pr ON pr.id = ep.provider_id WHERE ep.name = :name""")
