"""SQL-level tests: run the real migrations against PostgreSQL through psql only.

No Python database driver is needed, so these tests run anywhere psql can reach a server.
Point them at a server with superuser rights (they create and drop a scratch database):

    ONECHAT_TEST_PG="host=localhost port=5432 user=postgres password=..." pytest tests/sql

They are skipped when psql is missing or ONECHAT_TEST_PG is unset and no local server answers.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import uuid
from dataclasses import dataclass

import pytest

from onechat.db import schema_0001, schema_0002, schema_0003, schema_0004, schema_0005, schema_0006, schema_0007, schema_0008

BASE_DSN = os.environ.get("ONECHAT_TEST_PG", "host=localhost port=5432 user=postgres")


class SqlError(Exception):
    pass


@dataclass
class Pg:
    dsn: str

    def run(self, sql: str, role: str | None = None, tenant: str | None = None) -> list[list[str]]:
        """Run SQL in one psql session. Optionally SET ROLE and set the tenant context first.

        Returns rows of the last statement that produced output, as lists of strings.
        Raises SqlError with the server message on failure.
        """
        prefix = ""
        if role:
            prefix += f"SET ROLE {role};\n"
        if tenant is not None:
            prefix += f"SELECT set_config('app.tenant_id', '{tenant}', false) \\g /dev/null\n"
        proc = subprocess.run(
            ["psql", self.dsn, "-X", "-q", "-At", "-F", "|", "-v", "ON_ERROR_STOP=1"],
            input=prefix + sql, capture_output=True, text=True, timeout=60,
        )
        if proc.returncode != 0:
            raise SqlError(proc.stderr.strip())
        return [line.split("|") for line in proc.stdout.splitlines() if line.strip()]

    def scalar(self, sql: str, **kw) -> str:
        rows = self.run(sql, **kw)
        return rows[-1][0] if rows else ""


def _server_available() -> bool:
    if not shutil.which("psql"):
        return False
    proc = subprocess.run(["psql", BASE_DSN, "-X", "-Atc", "select 1"], capture_output=True, text=True, timeout=10)
    return proc.returncode == 0


@pytest.fixture(scope="session")
def admin() -> Pg:
    if not _server_available():
        pytest.skip("PostgreSQL not reachable via psql (set ONECHAT_TEST_PG)")
    return Pg(BASE_DSN)


def migrate_up(pg: Pg) -> None:
    pg.run(schema_0001.UPGRADE)
    pg.run(schema_0002.UPGRADE)
    pg.run(schema_0003.UPGRADE)
    pg.run(schema_0004.UPGRADE)
    pg.run(schema_0005.UPGRADE)
    pg.run(schema_0006.UPGRADE)
    pg.run(schema_0007.UPGRADE)
    pg.run(schema_0008.UPGRADE)


def migrate_down(pg: Pg) -> None:
    pg.run(schema_0008.DOWNGRADE)
    pg.run(schema_0007.DOWNGRADE)
    pg.run(schema_0006.DOWNGRADE)
    pg.run(schema_0005.DOWNGRADE)
    pg.run(schema_0004.DOWNGRADE)
    pg.run(schema_0003.DOWNGRADE)
    pg.run(schema_0002.DOWNGRADE)
    pg.run(schema_0001.DOWNGRADE)


@pytest.fixture(scope="session")
def db(admin: Pg):
    """A scratch database at migration head, with role attributes as infra/postgres/ensure-roles.sh sets them."""
    name = "onechat_sqltest_" + uuid.uuid4().hex[:10]
    admin.run(f"CREATE DATABASE {name};")
    pg = Pg(f"{BASE_DSN} dbname={name}")
    migrate_up(pg)
    admin.run("ALTER ROLE onechat_platform BYPASSRLS; ALTER ROLE onechat_app NOBYPASSRLS; ALTER ROLE onechat_gateway NOBYPASSRLS;")
    yield pg
    admin.run(f"DROP DATABASE IF EXISTS {name} WITH (FORCE);")


@pytest.fixture(scope="session")
def two_tenants(db: Pg) -> dict[str, str]:
    """Two active tenants (A, B), one row per tenant-owned table for each, created as the platform role."""
    ids = {"A": str(uuid.uuid4()), "B": str(uuid.uuid4())}
    user = str(uuid.uuid4())
    prov = str(uuid.uuid4())
    prof = str(uuid.uuid4())
    db.run(f"""
      INSERT INTO users (id, email, password_hash, full_name) VALUES ('{user}', 'owner@acme.example', 'x', 'Test Owner');
      INSERT INTO providers (id, kind, name, base_url) VALUES ('{prov}', 'openai', 'test-openai', 'https://api.example.test/v1');
      INSERT INTO embedding_profiles (id, name, backend, provider_id, model_name, dimension, max_input_tokens, is_private, is_default)
        VALUES ('{prof}', 'hosted-test', 'hosted', '{prov}', 'embed-test', 1024, 8000, false, true);
      INSERT INTO models (provider_id, model_name, display_name, context_window, max_output_tokens)
        VALUES ('{prov}', 'fixture-chat', 'Fixture chat', 128000, 4096);
      INSERT INTO plan_model_policies (plan_id, model_id, position)
        VALUES ((SELECT id FROM plans WHERE code='starter'), (SELECT id FROM models WHERE model_name='fixture-chat'), 9);
    """, role="onechat_platform")
    for label, tid in ids.items():
        slug = f"tenant-{label.lower()}"
        db.run(f"""
          INSERT INTO tenants (id, slug, name, status, plan_id, embedding_profile_id)
            VALUES ('{tid}', '{slug}', 'Tenant {label}', 'active', (SELECT id FROM plans WHERE code='starter'), '{prof}');
          INSERT INTO memberships (tenant_id, user_id, role) VALUES ('{tid}', '{user}', 'tenant_admin');
          INSERT INTO tenant_settings (tenant_id, version, data, is_active) VALUES ('{tid}', 1, '{{}}', true);
          INSERT INTO faqs (tenant_id, question_en, answer_en, content_hash) VALUES ('{tid}', 'Q {label}', 'A {label}', '\\x00');
          INSERT INTO glossary_terms (tenant_id, canonical) VALUES ('{tid}', 'term {label}');
          INSERT INTO entity_patterns (tenant_id, name, kind, pattern) VALUES ('{tid}', 'sku', 'regex', 'X-[0-9]+');
          INSERT INTO documents (tenant_id, title, source_type, detected_type, size_bytes, sha256, storage_key)
            VALUES ('{tid}', 'Doc {label}', 'upload', 'pdf', 10, '\\x01', 'tenants/{tid}/uploads/x.pdf');
          INSERT INTO ingestion_jobs (tenant_id, kind) VALUES ('{tid}', 'ingest');
          INSERT INTO web_sources (tenant_id, root_url, registered_domain) VALUES ('{tid}', 'https://{slug}.example', '{slug}.example');
          INSERT INTO web_pages (tenant_id, web_source_id, url)
            VALUES ('{tid}', (SELECT id FROM web_sources WHERE tenant_id='{tid}'), 'https://{slug}.example/a');
          INSERT INTO tenant_model_assignments (tenant_id, model_id, position)
            VALUES ('{tid}', (SELECT id FROM models WHERE model_name='fixture-chat'), 9);
          INSERT INTO widget_keys (tenant_id, public_key, name, allowed_origins)
            VALUES ('{tid}', 'oc_pk_{(label * 24)}', 'site', ARRAY['https://{slug}.example']);
          INSERT INTO conversations (tenant_id, channel) VALUES ('{tid}', 'widget');
          INSERT INTO messages (tenant_id, conversation_id, role, content)
            VALUES ('{tid}', (SELECT id FROM conversations WHERE tenant_id='{tid}'), 'user', 'hello {label}');
          INSERT INTO usage_events (tenant_id, request_id, kind) VALUES ('{tid}', 'r-{label}', 'chat');
          INSERT INTO usage_daily (tenant_id, day) VALUES ('{tid}', current_date);
          INSERT INTO eval_questions (tenant_id, question, lang, category) VALUES ('{tid}', 'q', 'en', 'howto');
          INSERT INTO eval_runs (tenant_id) VALUES ('{tid}');
          INSERT INTO tenant_consents (tenant_id, user_id, notice_version, processing_mode) VALUES ('{tid}', '{user}', 1, 'standard');
          INSERT INTO subscriptions (tenant_id, plan_id, current_period_start, current_period_end)
            VALUES ('{tid}', (SELECT id FROM plans WHERE code='starter'), now(), now() + interval '30 days');
          INSERT INTO payment_records (tenant_id, amount_minor, method, period_start, period_end, recorded_by)
            VALUES ('{tid}', 150000, 'manual', now(), now() + interval '30 days', '{user}');
          INSERT INTO audit_log (actor_kind, tenant_id, action) VALUES ('system', '{tid}', 'test.{label}');
        """, role="onechat_platform")
    ids["user"] = user
    ids["provider"] = prov
    ids["profile"] = prof
    return ids
