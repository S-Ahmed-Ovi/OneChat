"""Phase 3 statements: uploads, quotas, ingestion jobs, web sources and pages, crawl scheduling, re-indexing."""
from __future__ import annotations

from .sql import APP, PLATFORM, stmt

# ============================================================================ quotas (app role)
PLAN_LIMITS_APP = stmt("plan_limits_app", APP, """
SELECT p.code AS plan_code, p.max_documents, p.max_storage_bytes, p.max_file_bytes, p.max_web_sources, p.max_pages_per_crawl
FROM tenants t JOIN plans p ON p.id = t.plan_id""", tenant=True)
QUOTA_USAGE_APP = stmt("quota_usage_app", APP, """
SELECT count(*) AS documents, COALESCE(sum(size_bytes), 0)::bigint AS bytes,
       count(*) FILTER (WHERE source_type = 'web') AS web_documents
FROM documents WHERE deleted_at IS NULL""", tenant=True)

# ============================================================================ documents (app role)
DOC_COLS = """id, title, source_type, web_source_id, original_filename, detected_type, size_bytes, storage_key, status,
status_reason, progress, page_count, chunk_count, token_count, languages, indexed_generation, indexed_kb_version,
created_at, updated_at"""
DOCUMENT_INSERT_QUEUED_APP = stmt("document_insert_queued_app", APP, f"""
INSERT INTO documents (id, tenant_id, title, source_type, web_source_id, original_filename, detected_type, size_bytes, sha256,
                       storage_key, status, created_by)
VALUES (:id, app_tenant_id(), :title, :source_type, :web_source_id, :original_filename, :detected_type, :size_bytes, :sha256,
        :storage_key, 'queued', :created_by)
RETURNING {DOC_COLS}""", tenant=True)
DOCUMENT_GET_APP = stmt("document_get_app", APP,
                        f"SELECT {DOC_COLS} FROM documents WHERE id = :id AND deleted_at IS NULL", tenant=True)
DOCUMENT_SET_STATUS_APP = stmt("document_set_status_app", APP, """
UPDATE documents SET status = CAST(:status AS doc_status), progress = :progress, status_reason = :reason
WHERE id = :id AND deleted_at IS NULL RETURNING id""", tenant=True)
DOCUMENT_SET_TITLE_APP = stmt("document_set_title_app", APP, """
UPDATE documents SET title = :title WHERE id = :id AND deleted_at IS NULL RETURNING id""", tenant=True)
DOCUMENT_SOFT_DELETE_APP = stmt("document_soft_delete_app", APP, """
UPDATE documents SET deleted_at = now(), status = 'deleting' WHERE id = :id AND deleted_at IS NULL
RETURNING id, storage_key, source_type""", tenant=True)
DOCUMENTS_READY_APP = stmt("documents_ready_app", APP, f"""
SELECT {DOC_COLS} FROM documents WHERE deleted_at IS NULL AND status = 'ready' ORDER BY created_at""", tenant=True)
DOCUMENTS_CHANGED_SINCE_APP = stmt("documents_changed_since_app", APP, f"""
SELECT {DOC_COLS} FROM documents
WHERE deleted_at IS NULL AND status = 'ready' AND updated_at >= :since AND indexed_generation IS DISTINCT FROM :generation
ORDER BY updated_at""", tenant=True)
DOCUMENTS_SET_GENERATION_APP = stmt("documents_set_generation_app", APP, """
UPDATE documents SET indexed_generation = :generation WHERE id = ANY(CAST(:ids AS uuid[])) AND deleted_at IS NULL""", tenant=True)
DOCUMENTS_STALE_APP = stmt("documents_stale_app", APP, f"""
SELECT {DOC_COLS} FROM documents
WHERE deleted_at IS NULL AND status IN ('queued','parsing','chunking','embedding','indexing') AND updated_at < :before""",
                           tenant=True)

# ============================================================================ jobs (app role)
JOB_COLS = "id, document_id, kind, status, stage, progress, attempts, error_code, error_detail, params, created_at, started_at, finished_at"
JOB_INSERT_APP = stmt("job_insert_app", APP, f"""
INSERT INTO ingestion_jobs (id, tenant_id, document_id, kind, status, params)
VALUES (:id, app_tenant_id(), :document_id, :kind, 'queued', CAST(:params AS jsonb)) RETURNING {JOB_COLS}""", tenant=True)
JOB_UPDATE_APP = stmt("job_update_app", APP, """
UPDATE ingestion_jobs SET status = :status, stage = :stage, progress = :progress, error_code = :error_code,
       error_detail = :error_detail, attempts = attempts + CASE WHEN :status = 'running' AND started_at IS NULL THEN 1 ELSE 0 END,
       started_at = COALESCE(started_at, CASE WHEN :status = 'running' THEN now() END),
       finished_at = CASE WHEN :status IN ('succeeded','failed','cancelled') THEN now() END
WHERE id = :id RETURNING id""", tenant=True)
JOB_RETRY_APP = stmt("job_retry_app", APP, """
UPDATE ingestion_jobs SET attempts = attempts + 1, status = 'queued', error_code = :error_code, error_detail = :error_detail
WHERE id = :id RETURNING attempts""", tenant=True)
JOBS_LIST_APP = stmt("jobs_list_app", APP, f"""
SELECT {JOB_COLS} FROM ingestion_jobs ORDER BY created_at DESC LIMIT :limit""", tenant=True)
JOBS_FOR_DOCUMENT_APP = stmt("jobs_for_document_app", APP, f"""
SELECT {JOB_COLS} FROM ingestion_jobs WHERE document_id = :document_id ORDER BY created_at DESC LIMIT 10""", tenant=True)
JOB_ACTIVE_KIND_APP = stmt("job_active_kind_app", APP, """
SELECT id FROM ingestion_jobs WHERE kind = :kind AND status IN ('queued','running') LIMIT 1""", tenant=True)

# ============================================================================ web sources & pages (app role)
WS_COLS = """id, root_url, registered_domain, include_patterns, exclude_patterns, max_depth, max_pages,
EXTRACT(EPOCH FROM recrawl_interval)::int AS recrawl_seconds, is_enabled, last_crawl_at, last_status, last_error,
next_crawl_at, pages_seen, pages_indexed, created_at"""
WEB_SOURCE_INSERT_APP = stmt("web_source_insert_app", APP, f"""
INSERT INTO web_sources (tenant_id, root_url, registered_domain, include_patterns, exclude_patterns, max_depth, max_pages,
                         recrawl_interval, next_crawl_at)
VALUES (app_tenant_id(), :root_url, :registered_domain, :include_patterns, :exclude_patterns, :max_depth, :max_pages,
        make_interval(secs => CAST(:recrawl_seconds AS int)), now())
RETURNING {WS_COLS}""", tenant=True)
WEB_SOURCES_LIST_APP = stmt("web_sources_list_app", APP, f"SELECT {WS_COLS} FROM web_sources ORDER BY created_at", tenant=True)
WEB_SOURCE_GET_APP = stmt("web_source_get_app", APP, f"SELECT {WS_COLS} FROM web_sources WHERE id = :id", tenant=True)
WEB_SOURCE_UPDATE_APP = stmt("web_source_update_app", APP, f"""
UPDATE web_sources SET include_patterns = :include_patterns, exclude_patterns = :exclude_patterns, max_depth = :max_depth,
       max_pages = :max_pages, recrawl_interval = make_interval(secs => CAST(:recrawl_seconds AS int)), is_enabled = :is_enabled,
       next_crawl_at = CASE WHEN :is_enabled THEN COALESCE(next_crawl_at, now()) END
WHERE id = :id RETURNING {WS_COLS}""", tenant=True)
WEB_SOURCE_DELETE_APP = stmt("web_source_delete_app", APP, "DELETE FROM web_sources WHERE id = :id RETURNING id", tenant=True)
WEB_SOURCE_FINISHED_APP = stmt("web_source_finished_app", APP, """
UPDATE web_sources SET last_crawl_at = now(), last_status = :status, last_error = :error, pages_seen = :pages_seen,
       pages_indexed = :pages_indexed, claimed_until = NULL,
       next_crawl_at = CASE WHEN recrawl_interval IS NULL OR NOT is_enabled THEN NULL ELSE now() + recrawl_interval END
WHERE id = :id RETURNING id""", tenant=True)
WEB_PAGES_FOR_SOURCE_APP = stmt("web_pages_for_source_app", APP, """
SELECT id, url, content_hash, text_hash, document_id, http_status, etag, last_modified, last_fetched_at
FROM web_pages WHERE web_source_id = :web_source_id""", tenant=True)
WEB_PAGE_UPSERT_APP = stmt("web_page_upsert_app", APP, """
INSERT INTO web_pages (tenant_id, web_source_id, url, content_hash, text_hash, document_id, http_status, etag, last_modified,
                       last_fetched_at, last_changed_at)
VALUES (app_tenant_id(), :web_source_id, :url, :content_hash, :text_hash, :document_id, :http_status, :etag, :last_modified,
        now(), CASE WHEN :changed THEN now() END)
ON CONFLICT (tenant_id, web_source_id, url) DO UPDATE SET
  content_hash = EXCLUDED.content_hash, text_hash = EXCLUDED.text_hash, document_id = EXCLUDED.document_id,
  http_status = EXCLUDED.http_status, etag = EXCLUDED.etag, last_modified = EXCLUDED.last_modified, last_fetched_at = now(),
  last_changed_at = CASE WHEN :changed THEN now() ELSE web_pages.last_changed_at END
RETURNING id""", tenant=True)
WEB_PAGE_DELETE_APP = stmt("web_page_delete_app", APP, "DELETE FROM web_pages WHERE id = :id RETURNING document_id", tenant=True)

# ============================================================================ platform: scheduler and re-index
CRAWL_CLAIM_DUE = stmt("crawl_claim_due", PLATFORM, """
UPDATE web_sources ws SET claimed_until = now() + interval '2 hours'
WHERE ws.id IN (
  SELECT w.id FROM web_sources w JOIN tenants t ON t.id = w.tenant_id
  WHERE w.is_enabled AND w.next_crawl_at <= now() AND (w.claimed_until IS NULL OR w.claimed_until < now())
    AND t.status = 'active'
  ORDER BY w.next_crawl_at LIMIT :limit FOR UPDATE OF w SKIP LOCKED)
RETURNING ws.id, ws.tenant_id""")
TENANTS_STALE_INGEST = stmt("tenants_stale_ingest", PLATFORM, """
SELECT DISTINCT tenant_id FROM documents
WHERE deleted_at IS NULL AND status IN ('queued','parsing','chunking','embedding','indexing') AND updated_at < :before""")
TENANT_INDEX_STATE = stmt("tenant_index_state", PLATFORM, """
SELECT id, status, index_generation, reindex_target_generation, embedding_profile_id, index_embedding_profile_id
FROM tenants WHERE id = :id""")
TENANT_REQUEST_REINDEX = stmt("tenant_request_reindex", PLATFORM, """
UPDATE tenants SET reindex_target_generation = COALESCE(reindex_target_generation, index_generation + 1)
WHERE id = :id AND status = 'active' RETURNING index_generation, reindex_target_generation""")
TENANT_SET_LIVE_INDEX = stmt("tenant_set_live_index", PLATFORM, """
UPDATE tenants SET index_generation = :generation, index_embedding_profile_id = :profile_id, reindex_target_generation = NULL
WHERE id = :id AND reindex_target_generation = :generation RETURNING id""")
PROFILE_FULL = stmt("profile_full", PLATFORM, """
SELECT ep.id AS profile_id, ep.name AS profile_name, ep.backend AS profile_backend, ep.provider_id AS profile_provider_id,
       ep.base_url AS profile_base_url, ep.model_name AS profile_model, ep.dimension AS profile_dimension,
       ep.max_input_tokens AS profile_max_input_tokens, ep.query_prefix, ep.passage_prefix, ep.normalize AS profile_normalize,
       ep.gate_tau_low, ep.gate_tau_high, ep.gate_calibrated_at, pr.base_url AS provider_base_url, pr.kind AS provider_kind
FROM embedding_profiles ep LEFT JOIN providers pr ON pr.id = ep.provider_id WHERE ep.id = :id""")
DOCUMENTS_DELETED_SINCE_APP = stmt("documents_deleted_since_app", APP, """
SELECT id FROM documents WHERE deleted_at IS NOT NULL AND deleted_at >= :since""", tenant=True)
DOCUMENT_REPLACE_FILE_APP = stmt("document_replace_file_app", APP, """
UPDATE documents SET storage_key = :storage_key, size_bytes = :size_bytes, sha256 = :sha256, title = :title,
       detected_type = :detected_type, status = 'queued', progress = 0, status_reason = NULL
WHERE id = :id AND deleted_at IS NULL RETURNING id""", tenant=True)
