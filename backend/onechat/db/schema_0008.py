"""Assistant style only: the free-text prompt editor is removed.

Every workspace now sets up its assistant with the labelled style choices plus up to 300 words of "Additional
information" (tenant settings "style"; see rag/style.py). This drops what the free-text editor used:
- the prompts table (versioned system prompts and answer templates) and its prompt_kind type;
- plans.allows_custom_prompt (added in 0007).
The downgrade recreates both empty, with the same row-level security and grants as before.
"""

DROPPED_TENANT_TABLES = ("prompts",)

UPGRADE = r"""
DROP TABLE prompts;
DROP TYPE prompt_kind;
ALTER TABLE plans DROP COLUMN allows_custom_prompt;
"""

DOWNGRADE = r"""
ALTER TABLE plans ADD COLUMN allows_custom_prompt boolean NOT NULL DEFAULT false;
UPDATE plans SET allows_custom_prompt = true WHERE code = 'enterprise';
CREATE TYPE prompt_kind AS ENUM ('system','qa_template');
CREATE TABLE prompts (
  tenant_id  uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
  kind       prompt_kind NOT NULL,
  version    int NOT NULL,
  body       text NOT NULL CHECK (char_length(body) <= 8000),
  body_sha256 bytea NOT NULL,
  status     text NOT NULL DEFAULT 'draft' CHECK (status IN ('draft','published','archived')),
  lint       jsonb NOT NULL DEFAULT '{}',
  created_by uuid REFERENCES users(id),
  created_at timestamptz NOT NULL DEFAULT now(),
  published_at timestamptz,
  PRIMARY KEY (tenant_id, kind, version)
);
CREATE UNIQUE INDEX prompts_one_published ON prompts (tenant_id, kind) WHERE status = 'published';
ALTER TABLE prompts ENABLE ROW LEVEL SECURITY;
ALTER TABLE prompts FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON prompts USING (tenant_id = app_tenant_id()) WITH CHECK (tenant_id = app_tenant_id());
GRANT SELECT, INSERT, UPDATE, DELETE ON prompts TO onechat_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON prompts TO onechat_platform;
"""
