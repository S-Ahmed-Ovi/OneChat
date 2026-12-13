"""Initial OneChat schema (Phase 1).

Plain SQL so the same statements run from Alembic (migrations/versions/0001_initial.py)
and from the SQL-level test suite (tests/sql), which talks to PostgreSQL through psql only.

Roles (created by infra/postgres/init.sql with passwords; created here as NOLOGIN placeholders
if missing so the migration also works on a bare database):
  onechat_app       request path for tenant-scoped work; subject to RLS
  onechat_platform  platform-admin routes and cross-tenant jobs; BYPASSRLS (set by init.sql)
  onechat_gateway   LLM gateway key loader; may read encrypted key material and nothing else

Tenant context: every tenant-scoped transaction runs
    SELECT set_config('app.tenant_id', '<uuid>', true);
app_tenant_id() turns a missing or empty setting into NULL, so a forgotten set_config returns
zero rows instead of leaking or erroring.
"""

TENANT_TABLES = (
    "memberships", "tenant_settings", "prompts", "faqs", "glossary_terms", "entity_patterns",
    "documents", "ingestion_jobs", "web_sources", "web_pages", "tenant_model_assignments",
    "widget_keys", "conversations", "messages", "usage_events", "usage_daily",
    "eval_questions", "eval_runs", "tenant_consents", "subscriptions", "payment_records",
)

PLATFORM_TABLES = (
    "plans", "tenants", "users", "refresh_tokens", "email_outbox", "providers", "provider_keys",
    "models", "model_prices", "plan_model_policies", "provider_balance_snapshots", "audit_log",
    "embedding_profiles", "processing_notices",
)

UPGRADE = r"""
CREATE EXTENSION IF NOT EXISTS citext;

DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'onechat_app') THEN CREATE ROLE onechat_app NOLOGIN; END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'onechat_platform') THEN CREATE ROLE onechat_platform NOLOGIN; END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'onechat_gateway') THEN CREATE ROLE onechat_gateway NOLOGIN; END IF;
END $$;

CREATE FUNCTION app_tenant_id() RETURNS uuid LANGUAGE sql STABLE AS
$$ SELECT NULLIF(current_setting('app.tenant_id', true), '')::uuid $$;

CREATE FUNCTION set_updated_at() RETURNS trigger LANGUAGE plpgsql AS
$$ BEGIN NEW.updated_at := now(); RETURN NEW; END $$;

-- ===================================================================== platform
CREATE TYPE tenant_status AS ENUM ('pending','active','suspended','rejected','deleting');
CREATE TYPE index_tier AS ENUM ('dedicated','pooled');
CREATE TYPE member_role AS ENUM ('tenant_admin','tenant_member');
CREATE TYPE doc_status AS ENUM ('queued','parsing','chunking','embedding','indexing','ready','failed','deleting');
CREATE TYPE prompt_kind AS ENUM ('system','qa_template');
CREATE TYPE subscription_status AS ENUM ('trialing','active','past_due','paused','canceled');

CREATE TABLE plans (
  id                     uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  code                   text UNIQUE NOT NULL,
  name                   text NOT NULL,
  monthly_messages       int  NOT NULL CHECK (monthly_messages >= 0),
  max_documents          int  NOT NULL CHECK (max_documents >= 0),
  max_storage_bytes      bigint NOT NULL CHECK (max_storage_bytes >= 0),
  max_file_bytes         bigint NOT NULL CHECK (max_file_bytes BETWEEN 1 AND 52428800),
  max_web_sources        int  NOT NULL DEFAULT 0,
  max_pages_per_crawl    int  NOT NULL DEFAULT 0,
  index_replicas         smallint NOT NULL DEFAULT 0,
  answer_cache_ttl_s     int  NOT NULL DEFAULT 86400,
  reranker_mode          text NOT NULL DEFAULT 'none' CHECK (reranker_mode IN ('none','hosted','local')),
  rate_limit_rpm         int  NOT NULL DEFAULT 60,
  max_concurrent_chats   int  NOT NULL DEFAULT 5,
  message_retention_days int  NOT NULL DEFAULT 90,
  allows_private_processing boolean NOT NULL DEFAULT false,
  price_minor            bigint,
  currency               char(3) NOT NULL DEFAULT 'BDT',
  is_public              boolean NOT NULL DEFAULT true,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE TRIGGER plans_updated BEFORE UPDATE ON plans FOR EACH ROW EXECUTE FUNCTION set_updated_at();

CREATE TABLE providers (
  id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  kind        text NOT NULL CHECK (kind IN ('openai','anthropic','groq','gemini','openrouter','openai_compatible')),
  name        text NOT NULL UNIQUE,
  base_url    text NOT NULL,
  balance_mode text NOT NULL DEFAULT 'ledger' CHECK (balance_mode IN ('provider','ledger')),
  connect_timeout_ms int NOT NULL DEFAULT 2000,
  first_token_timeout_ms int NOT NULL DEFAULT 4000,
  total_timeout_ms int NOT NULL DEFAULT 30000,
  trains_on_api_data text NOT NULL DEFAULT 'unknown' CHECK (trains_on_api_data IN ('no','yes','unknown')),
  retention_summary text NOT NULL DEFAULT '',
  zdr_mode    text NOT NULL DEFAULT 'none' CHECK (zdr_mode IN ('none','account','request')),
  request_privacy_options jsonb NOT NULL DEFAULT '{}',
  paid_tier_confirmed boolean NOT NULL DEFAULT false,
  is_enabled  boolean NOT NULL DEFAULT true,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE TRIGGER providers_updated BEFORE UPDATE ON providers FOR EACH ROW EXECUTE FUNCTION set_updated_at();

CREATE TABLE embedding_profiles (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  name          text NOT NULL UNIQUE,
  backend       text NOT NULL CHECK (backend IN ('hosted','local_tei')),
  provider_id   uuid REFERENCES providers(id),
  base_url      text,
  model_name    text NOT NULL,
  dimension     int  NOT NULL CHECK (dimension BETWEEN 32 AND 4096),
  max_input_tokens int NOT NULL CHECK (max_input_tokens > 0),
  query_prefix  text NOT NULL DEFAULT '',
  passage_prefix text NOT NULL DEFAULT '',
  normalize     boolean NOT NULL DEFAULT true,
  is_private    boolean NOT NULL,
  is_default    boolean NOT NULL DEFAULT false,
  created_at timestamptz NOT NULL DEFAULT now(),
  CHECK ((backend = 'hosted') = (provider_id IS NOT NULL)),
  CHECK (backend = 'hosted' OR base_url IS NOT NULL),
  CHECK (NOT (backend = 'hosted' AND is_private))
);
CREATE UNIQUE INDEX embedding_profiles_one_default ON embedding_profiles (is_private) WHERE is_default;

CREATE TABLE tenants (
  id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  slug            citext UNIQUE NOT NULL CHECK (slug ~ '^[a-z0-9][a-z0-9-]{1,46}[a-z0-9]$'),
  name            text NOT NULL CHECK (char_length(name) BETWEEN 1 AND 120),
  status          tenant_status NOT NULL DEFAULT 'pending',
  plan_id         uuid NOT NULL REFERENCES plans(id),
  kb_version      bigint NOT NULL DEFAULT 1,
  config_version  bigint NOT NULL DEFAULT 1,
  cache_epoch     bigint NOT NULL DEFAULT 1,
  index_generation int NOT NULL DEFAULT 1,
  index_tier      index_tier NOT NULL DEFAULT 'dedicated',
  reindex_target_generation int,
  processing_mode text NOT NULL DEFAULT 'standard' CHECK (processing_mode IN ('standard','private')),
  embedding_profile_id uuid REFERENCES embedding_profiles(id),
  provisioned_at timestamptz,
  approved_at timestamptz, approved_by uuid,
  status_reason text,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  deleted_at timestamptz,
  CHECK (status NOT IN ('active','suspended') OR embedding_profile_id IS NOT NULL)
);
CREATE INDEX tenants_status_created ON tenants (status, created_at DESC);
CREATE TRIGGER tenants_updated BEFORE UPDATE ON tenants FOR EACH ROW EXECUTE FUNCTION set_updated_at();

CREATE FUNCTION check_tenant_processing() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE prof_private boolean; plan_private boolean;
BEGIN
  IF NEW.embedding_profile_id IS NOT NULL THEN
    SELECT is_private INTO prof_private FROM embedding_profiles WHERE id = NEW.embedding_profile_id;
    IF NEW.processing_mode = 'private' AND NOT prof_private THEN
      RAISE EXCEPTION 'private processing requires a self-hosted embedding profile' USING ERRCODE = 'check_violation';
    END IF;
  END IF;
  IF NEW.processing_mode = 'private' THEN
    SELECT allows_private_processing INTO plan_private FROM plans WHERE id = NEW.plan_id;
    IF NOT plan_private THEN
      RAISE EXCEPTION 'plan does not allow private processing' USING ERRCODE = 'check_violation';
    END IF;
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER tenants_processing BEFORE INSERT OR UPDATE OF processing_mode, embedding_profile_id, plan_id
  ON tenants FOR EACH ROW EXECUTE FUNCTION check_tenant_processing();

CREATE TABLE users (
  id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  email            citext UNIQUE NOT NULL CHECK (char_length(email) <= 254 AND email ~ '^[^@\s]+@[^@\s]+\.[^@\s]+$'),
  password_hash    text NOT NULL,
  full_name        text NOT NULL CHECK (char_length(full_name) BETWEEN 1 AND 120),
  is_platform_admin boolean NOT NULL DEFAULT false,
  status           text NOT NULL DEFAULT 'active' CHECK (status IN ('active','disabled')),
  email_verified_at timestamptz,
  last_login_at    timestamptz,
  locale           text NOT NULL DEFAULT 'en' CHECK (locale IN ('en','bn')),
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE TRIGGER users_updated BEFORE UPDATE ON users FOR EACH ROW EXECUTE FUNCTION set_updated_at();

CREATE TABLE refresh_tokens (
  id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id     uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  family_id   uuid NOT NULL,
  token_hash  bytea NOT NULL UNIQUE,
  expires_at  timestamptz NOT NULL,
  revoked_at  timestamptz,
  replaced_by uuid,
  user_agent  text, ip inet,
  created_at  timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX refresh_tokens_user_family ON refresh_tokens (user_id, family_id);

CREATE TABLE email_outbox (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  to_email citext NOT NULL, template text NOT NULL, locale text NOT NULL DEFAULT 'en',
  payload jsonb NOT NULL DEFAULT '{}', status text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','sent','failed','logged')),
  attempts int NOT NULL DEFAULT 0, last_error text,
  created_at timestamptz NOT NULL DEFAULT now(), sent_at timestamptz
);
CREATE INDEX email_outbox_pending ON email_outbox (created_at) WHERE status = 'pending';

CREATE TABLE provider_keys (
  id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  provider_id uuid NOT NULL REFERENCES providers(id) ON DELETE CASCADE,
  label       text NOT NULL,
  ciphertext  bytea NOT NULL,
  nonce       bytea NOT NULL,
  wrapped_dek bytea NOT NULL,
  kek_id      text NOT NULL,
  key_last4   text NOT NULL,
  fingerprint bytea NOT NULL UNIQUE,
  status      text NOT NULL DEFAULT 'active' CHECK (status IN ('active','disabled','invalid')),
  last_used_at timestamptz, last_test_at timestamptz, last_test_ok boolean, last_test_detail text,
  created_by uuid, created_at timestamptz NOT NULL DEFAULT now(), rotated_at timestamptz
);
CREATE INDEX provider_keys_provider ON provider_keys (provider_id, status);

CREATE TABLE models (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  provider_id   uuid NOT NULL REFERENCES providers(id) ON DELETE CASCADE,
  model_name    text NOT NULL,
  display_name  text NOT NULL,
  context_window int NOT NULL CHECK (context_window > 0),
  max_output_tokens int NOT NULL CHECK (max_output_tokens > 0),
  supports_prompt_cache boolean NOT NULL DEFAULT false,
  is_enabled    boolean NOT NULL DEFAULT true,
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (provider_id, model_name)
);

CREATE TABLE model_prices (
  model_id       uuid NOT NULL REFERENCES models(id) ON DELETE CASCADE,
  effective_from timestamptz NOT NULL,
  input_micros_per_mtok        bigint NOT NULL CHECK (input_micros_per_mtok >= 0),
  cached_input_micros_per_mtok bigint CHECK (cached_input_micros_per_mtok >= 0),
  output_micros_per_mtok       bigint NOT NULL CHECK (output_micros_per_mtok >= 0),
  PRIMARY KEY (model_id, effective_from)
);

CREATE TABLE plan_model_policies (
  plan_id  uuid NOT NULL REFERENCES plans(id) ON DELETE CASCADE,
  model_id uuid NOT NULL REFERENCES models(id) ON DELETE CASCADE,
  position smallint NOT NULL CHECK (position >= 0),
  PRIMARY KEY (plan_id, model_id),
  UNIQUE (plan_id, position)
);

CREATE TABLE provider_balance_snapshots (
  provider_key_id uuid NOT NULL REFERENCES provider_keys(id) ON DELETE CASCADE,
  observed_at timestamptz NOT NULL DEFAULT now(),
  source      text NOT NULL CHECK (source IN ('provider','ledger')),
  balance_micros bigint,
  spend_micros   bigint NOT NULL DEFAULT 0,
  PRIMARY KEY (provider_key_id, observed_at)
);

CREATE TABLE audit_log (
  id          bigint GENERATED ALWAYS AS IDENTITY,
  occurred_at timestamptz NOT NULL DEFAULT now(),
  actor_user_id uuid, actor_kind text NOT NULL CHECK (actor_kind IN ('user','system')),
  tenant_id   uuid,
  action      text NOT NULL,
  target_type text, target_id text,
  before jsonb, after jsonb,
  ip inet, user_agent text, request_id text,
  PRIMARY KEY (id, occurred_at)
);
CREATE INDEX audit_log_tenant ON audit_log (tenant_id, occurred_at DESC);
CREATE INDEX audit_log_action ON audit_log (action, occurred_at DESC);

CREATE TABLE processing_notices (
  version     int PRIMARY KEY CHECK (version > 0),
  body_en     text NOT NULL,
  body_bn     text NOT NULL,
  published_at timestamptz NOT NULL DEFAULT now()
);

-- ===================================================================== tenant-owned
CREATE TABLE memberships (
  tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
  user_id   uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  role      member_role NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (tenant_id, user_id)
);
CREATE INDEX memberships_user ON memberships (user_id);

CREATE TABLE tenant_settings (
  tenant_id  uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
  version    int  NOT NULL,
  data       jsonb NOT NULL,
  is_active  boolean NOT NULL DEFAULT false,
  created_by uuid REFERENCES users(id),
  created_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (tenant_id, version)
);
CREATE UNIQUE INDEX tenant_settings_one_active ON tenant_settings (tenant_id) WHERE is_active;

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

CREATE TABLE faqs (
  id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id   uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
  question_bn text, question_en text, answer_bn text, answer_en text,
  aliases     text[] NOT NULL DEFAULT '{}',
  translated_from text CHECK (translated_from IN ('bn','en')),
  is_enabled  boolean NOT NULL DEFAULT true,
  source      text NOT NULL DEFAULT 'manual' CHECK (source IN ('manual','csv')),
  content_hash bytea NOT NULL,
  sort_order  int NOT NULL DEFAULT 0,
  created_by uuid, created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now(),
  CHECK (coalesce(question_bn, question_en) IS NOT NULL AND coalesce(answer_bn, answer_en) IS NOT NULL)
);
CREATE INDEX faqs_tenant ON faqs (tenant_id, is_enabled, sort_order);
CREATE TRIGGER faqs_updated BEFORE UPDATE ON faqs FOR EACH ROW EXECUTE FUNCTION set_updated_at();

CREATE TABLE glossary_terms (
  id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id   uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
  canonical   text NOT NULL,
  variants_en text[] NOT NULL DEFAULT '{}',
  variants_roman text[] NOT NULL DEFAULT '{}',
  variants_bn text[] NOT NULL DEFAULT '{}',
  expand_bn   text NOT NULL DEFAULT '',
  expand_en   text NOT NULL DEFAULT '',
  in_scope    boolean NOT NULL DEFAULT true,
  created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (tenant_id, canonical)
);
CREATE TRIGGER glossary_updated BEFORE UPDATE ON glossary_terms FOR EACH ROW EXECUTE FUNCTION set_updated_at();

CREATE TABLE entity_patterns (
  id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id   uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
  name        text NOT NULL,
  kind        text NOT NULL CHECK (kind IN ('regex','keywords')),
  pattern     text NOT NULL DEFAULT '' CHECK (char_length(pattern) <= 300),
  keywords    text[] NOT NULL DEFAULT '{}',
  normalize   text NOT NULL DEFAULT 'upper_nospace',
  mode        text NOT NULL DEFAULT 'boost' CHECK (mode IN ('boost','filter')),
  boost       real NOT NULL DEFAULT 2.0 CHECK (boost BETWEEN 0 AND 10),
  is_enabled  boolean NOT NULL DEFAULT true,
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (tenant_id, name)
);

CREATE TABLE documents (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id     uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
  title         text NOT NULL,
  source_type   text NOT NULL CHECK (source_type IN ('upload','web')),
  web_source_id uuid,
  original_filename text,
  detected_type text NOT NULL,
  size_bytes    bigint NOT NULL CHECK (size_bytes >= 0),
  sha256        bytea NOT NULL,
  storage_key   text NOT NULL,
  status        doc_status NOT NULL DEFAULT 'queued',
  status_reason text,
  progress      smallint NOT NULL DEFAULT 0 CHECK (progress BETWEEN 0 AND 100),
  page_count int, chunk_count int, token_count int,
  languages     text[] NOT NULL DEFAULT '{}',
  indexed_generation int,
  indexed_kb_version bigint,
  created_by uuid, created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now(),
  deleted_at timestamptz
);
CREATE UNIQUE INDEX documents_dedupe ON documents (tenant_id, sha256) WHERE deleted_at IS NULL;
CREATE INDEX documents_tenant_status ON documents (tenant_id, status, updated_at DESC);
CREATE INDEX documents_tenant_source ON documents (tenant_id, web_source_id);
CREATE TRIGGER documents_updated BEFORE UPDATE ON documents FOR EACH ROW EXECUTE FUNCTION set_updated_at();

CREATE TABLE ingestion_jobs (
  id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id   uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
  document_id uuid REFERENCES documents(id) ON DELETE CASCADE,
  kind        text NOT NULL CHECK (kind IN ('provision','ingest','reindex_doc','reindex_tenant','crawl','delete','warmup','export','purge')),
  status      text NOT NULL DEFAULT 'queued' CHECK (status IN ('queued','running','succeeded','failed','cancelled')),
  stage       text,
  progress    smallint NOT NULL DEFAULT 0 CHECK (progress BETWEEN 0 AND 100),
  attempts    smallint NOT NULL DEFAULT 0,
  error_code  text,
  error_detail text,
  params      jsonb NOT NULL DEFAULT '{}',
  created_at timestamptz NOT NULL DEFAULT now(), started_at timestamptz, finished_at timestamptz
);
CREATE INDEX ingestion_jobs_tenant_status ON ingestion_jobs (tenant_id, status, created_at DESC);
CREATE INDEX ingestion_jobs_tenant_doc ON ingestion_jobs (tenant_id, document_id);

CREATE TABLE web_sources (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id     uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
  root_url      text NOT NULL,
  registered_domain text NOT NULL,
  include_patterns text[] NOT NULL DEFAULT '{}',
  exclude_patterns text[] NOT NULL DEFAULT '{}',
  max_depth     smallint NOT NULL DEFAULT 3,
  max_pages     int NOT NULL DEFAULT 200,
  recrawl_interval interval,
  is_enabled    boolean NOT NULL DEFAULT true,
  last_crawl_at timestamptz, last_status text, next_crawl_at timestamptz,
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (tenant_id, root_url)
);
CREATE INDEX web_sources_next ON web_sources (next_crawl_at) WHERE is_enabled;
ALTER TABLE documents ADD FOREIGN KEY (web_source_id) REFERENCES web_sources(id) ON DELETE SET NULL;

CREATE TABLE web_pages (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id     uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
  web_source_id uuid NOT NULL REFERENCES web_sources(id) ON DELETE CASCADE,
  url           text NOT NULL,
  content_hash  bytea,
  document_id   uuid REFERENCES documents(id) ON DELETE SET NULL,
  http_status   smallint, etag text, last_modified text,
  last_fetched_at timestamptz,
  UNIQUE (tenant_id, web_source_id, url)
);

CREATE TABLE tenant_model_assignments (
  tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
  model_id  uuid NOT NULL REFERENCES models(id),
  position  smallint NOT NULL CHECK (position >= 0),
  assigned_by uuid, created_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (tenant_id, model_id),
  UNIQUE (tenant_id, position)
);
CREATE FUNCTION check_tenant_model_allowed() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF NOT EXISTS (
    SELECT 1 FROM plan_model_policies pmp JOIN tenants t ON t.plan_id = pmp.plan_id
    WHERE t.id = NEW.tenant_id AND pmp.model_id = NEW.model_id
  ) THEN
    RAISE EXCEPTION 'model is not allowed by the tenant''s plan' USING ERRCODE = 'check_violation';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER tenant_model_allowed BEFORE INSERT OR UPDATE ON tenant_model_assignments
  FOR EACH ROW EXECUTE FUNCTION check_tenant_model_allowed();

CREATE TABLE widget_keys (
  id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id   uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
  public_key  text NOT NULL UNIQUE CHECK (public_key ~ '^oc_pk_[A-Za-z0-9]{24}$'),
  name        text NOT NULL,
  allowed_origins text[] NOT NULL,
  rate_limit_rpm int,
  is_enabled  boolean NOT NULL DEFAULT true,
  created_at timestamptz NOT NULL DEFAULT now(), revoked_at timestamptz,
  CHECK (cardinality(allowed_origins) BETWEEN 0 AND 20)
);
CREATE INDEX widget_keys_tenant ON widget_keys (tenant_id);

CREATE TABLE conversations (
  id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id   uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
  channel     text NOT NULL CHECK (channel IN ('widget','playground')),
  widget_key_id uuid REFERENCES widget_keys(id) ON DELETE SET NULL,
  visitor_hash bytea,
  reply_lang  text,
  started_at timestamptz NOT NULL DEFAULT now(),
  last_message_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX conversations_tenant_last ON conversations (tenant_id, last_message_at DESC);

CREATE TABLE messages (
  id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id       uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
  conversation_id uuid NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
  role            text NOT NULL CHECK (role IN ('user','assistant')),
  content         text NOT NULL,
  detected_lang text, reply_lang text, intent text,
  outcome         text,
  cache_layer     text,
  sources         jsonb,
  feedback        smallint CHECK (feedback IN (-1,0,1)),
  feedback_note   text,
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX messages_tenant_created ON messages (tenant_id, created_at DESC);
CREATE INDEX messages_unanswered ON messages (tenant_id, outcome, created_at DESC) WHERE role = 'user';
CREATE INDEX messages_conversation ON messages (conversation_id, created_at);

CREATE TABLE usage_events (
  id            bigint GENERATED ALWAYS AS IDENTITY,
  tenant_id     uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
  occurred_at   timestamptz NOT NULL DEFAULT now(),
  request_id    text NOT NULL,
  kind          text NOT NULL CHECK (kind IN ('chat','embed','rerank','crawl','ingest','test')),
  channel       text,
  outcome       text,
  cache_layer   text,
  model_id      uuid, provider_id uuid, provider_key_id uuid,
  tokens_in int NOT NULL DEFAULT 0, tokens_cached_in int NOT NULL DEFAULT 0, tokens_out int NOT NULL DEFAULT 0,
  cost_micros   bigint NOT NULL DEFAULT 0,
  latency_ms int, ttft_ms int,
  timings       jsonb,
  reply_lang    text,
  PRIMARY KEY (id, occurred_at)
);
CREATE INDEX usage_events_tenant_time ON usage_events (tenant_id, occurred_at DESC);
CREATE INDEX usage_events_key_time ON usage_events (provider_key_id, occurred_at DESC);

CREATE TABLE usage_daily (
  tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE, day date NOT NULL,
  questions int NOT NULL DEFAULT 0, answers int NOT NULL DEFAULT 0, fallbacks int NOT NULL DEFAULT 0, errors int NOT NULL DEFAULT 0,
  cache_l0 int NOT NULL DEFAULT 0, cache_l1 int NOT NULL DEFAULT 0, cache_l2 int NOT NULL DEFAULT 0,
  tokens_in bigint NOT NULL DEFAULT 0, tokens_out bigint NOT NULL DEFAULT 0, cost_micros bigint NOT NULL DEFAULT 0,
  saved_cost_micros bigint NOT NULL DEFAULT 0,
  p50_ms int, p95_ms int, p95_ttft_ms int,
  PRIMARY KEY (tenant_id, day)
);

CREATE TABLE eval_questions (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
  question text NOT NULL, lang text NOT NULL CHECK (lang IN ('bn','en','banglish','mixed')),
  category text NOT NULL,
  expected_doc_ids uuid[] NOT NULL DEFAULT '{}', expected_sections text[] NOT NULL DEFAULT '{}',
  expected_facts jsonb NOT NULL DEFAULT '[]',
  must_refuse boolean NOT NULL DEFAULT false,
  pair_id uuid, previous_turn text,
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX eval_questions_tenant ON eval_questions (tenant_id, category);

CREATE TABLE eval_runs (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
  started_at timestamptz NOT NULL DEFAULT now(), finished_at timestamptz,
  config jsonb NOT NULL DEFAULT '{}', metrics jsonb, per_question jsonb
);
CREATE INDEX eval_runs_tenant ON eval_runs (tenant_id, started_at DESC);

CREATE TABLE tenant_consents (
  id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id   uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
  user_id     uuid NOT NULL REFERENCES users(id),
  notice_version int NOT NULL REFERENCES processing_notices(version),
  processing_mode text NOT NULL,
  accepted_at timestamptz NOT NULL DEFAULT now(),
  ip inet, user_agent text
);
CREATE INDEX tenant_consents_tenant ON tenant_consents (tenant_id, accepted_at DESC);

CREATE TABLE subscriptions (
  tenant_id     uuid PRIMARY KEY REFERENCES tenants(id) ON DELETE CASCADE,
  plan_id       uuid NOT NULL REFERENCES plans(id),
  status        subscription_status NOT NULL DEFAULT 'trialing',
  billing_mode  text NOT NULL DEFAULT 'manual',
  current_period_start timestamptz NOT NULL,
  current_period_end   timestamptz NOT NULL,
  trial_ends_at timestamptz,
  grace_days    smallint NOT NULL DEFAULT 7 CHECK (grace_days BETWEEN 0 AND 90),
  cancel_at     timestamptz,
  external_provider text, external_customer_id text, external_subscription_id text,
  updated_at timestamptz NOT NULL DEFAULT now(),
  CHECK (current_period_end > current_period_start)
);
CREATE TRIGGER subscriptions_updated BEFORE UPDATE ON subscriptions FOR EACH ROW EXECUTE FUNCTION set_updated_at();

CREATE TABLE payment_records (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id     uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
  amount_minor  bigint NOT NULL CHECK (amount_minor >= 0),
  currency      char(3) NOT NULL DEFAULT 'BDT',
  method        text NOT NULL,
  reference     text,
  period_start  timestamptz NOT NULL,
  period_end    timestamptz NOT NULL,
  recorded_by   uuid NOT NULL REFERENCES users(id),
  recorded_at   timestamptz NOT NULL DEFAULT now(),
  note          text,
  external_payment_id text,
  CHECK (period_end > period_start)
);
CREATE INDEX payment_records_tenant ON payment_records (tenant_id, recorded_at DESC);

-- ===================================================================== RLS
DO $$
DECLARE t text;
BEGIN
  FOREACH t IN ARRAY ARRAY[
    'memberships','tenant_settings','prompts','faqs','glossary_terms','entity_patterns','documents',
    'ingestion_jobs','web_sources','web_pages','tenant_model_assignments','widget_keys','conversations',
    'messages','usage_events','usage_daily','eval_questions','eval_runs','tenant_consents','subscriptions',
    'payment_records']
  LOOP
    EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
    EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY', t);
    EXECUTE format('CREATE POLICY tenant_isolation ON %I USING (tenant_id = app_tenant_id()) WITH CHECK (tenant_id = app_tenant_id())', t);
    EXECUTE format('GRANT SELECT, INSERT, UPDATE, DELETE ON %I TO onechat_app', t);
    EXECUTE format('GRANT SELECT, INSERT, UPDATE, DELETE ON %I TO onechat_platform', t);
  END LOOP;
END $$;

-- payment records are append-only for everyone; subscriptions may not be deleted by the request path
REVOKE UPDATE, DELETE ON payment_records FROM onechat_app, onechat_platform;
REVOKE INSERT, DELETE ON subscriptions FROM onechat_app;

-- tenants: the request path sees and updates only its own row (version counters); platform sees all
ALTER TABLE tenants ENABLE ROW LEVEL SECURITY;
ALTER TABLE tenants FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_self ON tenants TO onechat_app USING (id = app_tenant_id()) WITH CHECK (id = app_tenant_id());
CREATE POLICY platform_all ON tenants TO onechat_platform USING (true) WITH CHECK (true);
GRANT SELECT ON tenants TO onechat_app;
GRANT UPDATE (kb_version, config_version, cache_epoch) ON tenants TO onechat_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON tenants TO onechat_platform;

-- audit log: append-only; tenants read their own entries
ALTER TABLE audit_log ENABLE ROW LEVEL SECURITY;
ALTER TABLE audit_log FORCE ROW LEVEL SECURITY;
CREATE POLICY audit_tenant_read ON audit_log FOR SELECT TO onechat_app USING (tenant_id = app_tenant_id());
CREATE POLICY audit_tenant_insert ON audit_log FOR INSERT TO onechat_app WITH CHECK (tenant_id = app_tenant_id());
CREATE POLICY audit_platform ON audit_log TO onechat_platform USING (true) WITH CHECK (true);
GRANT SELECT, INSERT ON audit_log TO onechat_app, onechat_platform;

-- read-only reference data for the request path
GRANT SELECT ON plans, models, model_prices, plan_model_policies, embedding_profiles, processing_notices TO onechat_app;
GRANT SELECT (id, kind, name, base_url, connect_timeout_ms, first_token_timeout_ms, total_timeout_ms,
              trains_on_api_data, retention_summary, zdr_mode, request_privacy_options, paid_tier_confirmed, is_enabled)
  ON providers TO onechat_app;
GRANT SELECT (id, full_name, email, locale) ON users TO onechat_app;

-- platform role: everything else, except reading encrypted key material
GRANT SELECT, INSERT, UPDATE, DELETE ON plans, users, refresh_tokens, email_outbox, providers, models, model_prices,
  plan_model_policies, provider_balance_snapshots, embedding_profiles, processing_notices TO onechat_platform;
GRANT INSERT, UPDATE, DELETE ON provider_keys TO onechat_platform;
GRANT SELECT (id, provider_id, label, kek_id, key_last4, fingerprint, status, last_used_at, last_test_at, last_test_ok,
              last_test_detail, created_by, created_at, rotated_at) ON provider_keys TO onechat_platform;
REVOKE UPDATE, DELETE ON audit_log FROM onechat_platform;

-- gateway: only what the key loader and pricing need
GRANT SELECT (id, provider_id, ciphertext, nonce, wrapped_dek, kek_id, status) ON provider_keys TO onechat_gateway;
GRANT UPDATE (last_used_at) ON provider_keys TO onechat_gateway;
GRANT SELECT ON providers, models, model_prices, embedding_profiles TO onechat_gateway;

GRANT USAGE ON SCHEMA public TO onechat_app, onechat_platform, onechat_gateway;
GRANT USAGE ON ALL SEQUENCES IN SCHEMA public TO onechat_app, onechat_platform;
GRANT EXECUTE ON FUNCTION app_tenant_id() TO onechat_app, onechat_platform, onechat_gateway;
"""

DOWNGRADE = r"""
DROP TABLE IF EXISTS payment_records, subscriptions, tenant_consents, eval_runs, eval_questions, usage_daily,
  usage_events, messages, conversations, widget_keys, tenant_model_assignments, web_pages, documents, web_sources,
  ingestion_jobs, entity_patterns, glossary_terms, faqs, prompts, tenant_settings, memberships,
  processing_notices, audit_log, provider_balance_snapshots, plan_model_policies, model_prices, models,
  provider_keys, email_outbox, refresh_tokens, users, tenants, embedding_profiles, providers, plans CASCADE;
DROP FUNCTION IF EXISTS check_tenant_model_allowed();
DROP FUNCTION IF EXISTS check_tenant_processing();
DROP FUNCTION IF EXISTS set_updated_at();
DROP FUNCTION IF EXISTS app_tenant_id();
DROP TYPE IF EXISTS subscription_status, prompt_kind, doc_status, member_role, index_tier, tenant_status;
"""
