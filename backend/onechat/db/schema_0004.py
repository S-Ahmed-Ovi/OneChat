"""Phase 3: ingestion and crawling.

* tenants.index_embedding_profile_id — the embedding profile the LIVE index was built with. Queries and new uploads
  use it, so changing a workspace's profile never mixes vectors from two models: the new profile is used to build
  the next index generation, and this column moves only when the blue/green alias swap happens.
* web_sources: crawl bookkeeping (last error, page counts) and a claim column so the scheduler never enqueues the
  same source twice.
* web_pages.text_hash: change detection on extracted text (content_hash keeps the raw-bytes hash).
"""

UPGRADE = r"""
ALTER TABLE tenants ADD COLUMN index_embedding_profile_id uuid REFERENCES embedding_profiles(id);
UPDATE tenants SET index_embedding_profile_id = embedding_profile_id WHERE status IN ('active', 'suspended');

ALTER TABLE web_sources
  ADD COLUMN last_error text,
  ADD COLUMN pages_seen int NOT NULL DEFAULT 0,
  ADD COLUMN pages_indexed int NOT NULL DEFAULT 0,
  ADD COLUMN claimed_until timestamptz,
  ADD CONSTRAINT web_sources_limits CHECK (max_depth BETWEEN 0 AND 10 AND max_pages BETWEEN 1 AND 5000),
  ADD CONSTRAINT web_sources_interval CHECK (recrawl_interval IS NULL OR recrawl_interval >= interval '1 hour');

ALTER TABLE web_pages ADD COLUMN text_hash bytea, ADD COLUMN last_changed_at timestamptz;
"""

DOWNGRADE = r"""
ALTER TABLE web_pages DROP COLUMN last_changed_at, DROP COLUMN text_hash;
ALTER TABLE web_sources
  DROP CONSTRAINT web_sources_interval,
  DROP CONSTRAINT web_sources_limits,
  DROP COLUMN claimed_until,
  DROP COLUMN pages_indexed,
  DROP COLUMN pages_seen,
  DROP COLUMN last_error;
ALTER TABLE tenants DROP COLUMN index_embedding_profile_id;
"""
