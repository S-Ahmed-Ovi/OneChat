"""Schema, migration reversibility and Row-Level Security, tested against a real PostgreSQL."""
from __future__ import annotations

import uuid

import pytest

from onechat.db.schema_0001 import PLATFORM_TABLES as ALL_PLATFORM_TABLES
from onechat.db.schema_0001 import TENANT_TABLES as ALL_TENANT_TABLES
from onechat.db.schema_0007 import DROPPED_TABLES
from onechat.db.schema_0008 import DROPPED_TENANT_TABLES

from .conftest import Pg, SqlError, migrate_down, migrate_up

PLATFORM_TABLES = tuple(t for t in ALL_PLATFORM_TABLES if t not in DROPPED_TABLES)  # at migration head
TENANT_TABLES = tuple(t for t in ALL_TENANT_TABLES if t not in DROPPED_TENANT_TABLES)
TENANT_TABLES_WITH_DIRECT_TENANT_ID = TENANT_TABLES  # every tenant-owned table carries tenant_id


# ----------------------------------------------------------------------------- migrations
def test_migrations_are_reversible(admin: Pg):
    name = "onechat_sqlrev_" + uuid.uuid4().hex[:8]
    admin.run(f"CREATE DATABASE {name};")
    pg = Pg(f"{admin.dsn} dbname={name}")
    try:
        count = "SELECT count(*) FROM pg_tables WHERE schemaname = 'public'"
        assert pg.scalar(count) == "0"
        migrate_up(pg)
        assert int(pg.scalar(count)) == len(TENANT_TABLES) + len(PLATFORM_TABLES)
        migrate_down(pg)
        assert pg.scalar(count) == "0"
        assert pg.scalar("SELECT count(*) FROM pg_type WHERE typname IN ('tenant_status','doc_status')") == "0"
        assert pg.scalar("SELECT count(*) FROM pg_proc WHERE proname = 'app_tenant_id'") == "0"
        migrate_up(pg)  # and up again from clean
        assert int(pg.scalar(count)) == len(TENANT_TABLES) + len(PLATFORM_TABLES)
    finally:
        admin.run(f"DROP DATABASE IF EXISTS {name} WITH (FORCE);")


def test_every_tenant_table_has_forced_rls_and_tenant_first_index(db: Pg):
    rows = db.run("""
      SELECT c.relname, c.relrowsecurity, c.relforcerowsecurity
      FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
      WHERE n.nspname = 'public' AND c.relkind = 'r'
    """)
    flags = {r[0]: (r[1], r[2]) for r in rows}
    for table in TENANT_TABLES:
        assert flags[table] == ("t", "t"), table
    # every tenant table has an index (PK or secondary) whose first column is tenant_id
    for table in TENANT_TABLES:
        first_cols = db.run(f"""
          SELECT a.attname FROM pg_index i
          JOIN pg_attribute a ON a.attrelid = i.indrelid AND a.attnum = i.indkey[0]
          WHERE i.indrelid = '{table}'::regclass
        """)
        assert ["tenant_id"] in first_cols, f"{table} has no index starting with tenant_id"


def test_seed_plans_and_notice(db: Pg):
    assert db.scalar("SELECT string_agg(code, ',' ORDER BY code) FROM plans") == "enterprise,free,growth,starter"
    assert db.scalar("SELECT max(max_file_bytes) FROM plans") == str(50 * 1024 * 1024)
    assert db.scalar("SELECT count(*) FROM processing_notices WHERE version = 1 AND body_bn <> ''") == "1"


def test_file_size_ceiling_is_enforced(db: Pg):
    with pytest.raises(SqlError, match="check constraint"):
        db.run("UPDATE plans SET max_file_bytes = 52428801 WHERE code = 'free'", role="onechat_platform")


# ----------------------------------------------------------------------------- RLS isolation
@pytest.mark.parametrize("table", TENANT_TABLES_WITH_DIRECT_TENANT_ID)
def test_app_sees_only_its_tenant(db: Pg, two_tenants, table):
    a, b = two_tenants["A"], two_tenants["B"]
    seen_a = db.run(f"SELECT DISTINCT tenant_id FROM {table}", role="onechat_app", tenant=a)
    seen_b = db.run(f"SELECT DISTINCT tenant_id FROM {table}", role="onechat_app", tenant=b)
    assert seen_a == [[a]], table
    assert seen_b == [[b]], table


@pytest.mark.parametrize("table", TENANT_TABLES_WITH_DIRECT_TENANT_ID)
def test_app_without_tenant_context_sees_nothing(db: Pg, two_tenants, table):
    assert db.scalar(f"SELECT count(*) FROM {table}", role="onechat_app") == "0"
    assert db.scalar(f"SELECT count(*) FROM {table}", role="onechat_app", tenant="") == "0"


def test_app_cannot_write_into_another_tenant(db: Pg, two_tenants):
    a, b = two_tenants["A"], two_tenants["B"]
    with pytest.raises(SqlError, match="row-level security"):
        db.run(f"INSERT INTO glossary_terms (tenant_id, canonical) VALUES ('{b}', 'sneaky')", role="onechat_app", tenant=a)
    # updating or deleting B's rows from A's context silently affects nothing
    db.run(f"UPDATE faqs SET answer_en = 'hijacked' WHERE tenant_id = '{b}'", role="onechat_app", tenant=a)
    db.run(f"DELETE FROM documents WHERE tenant_id = '{b}'", role="onechat_app", tenant=a)
    assert db.scalar(f"SELECT answer_en FROM faqs WHERE tenant_id = '{b}'", role="onechat_platform") == "A B"
    assert db.scalar(f"SELECT count(*) FROM documents WHERE tenant_id = '{b}'", role="onechat_platform") == "1"
    # moving an own row to the other tenant is refused
    with pytest.raises(SqlError, match="row-level security"):
        db.run(f"UPDATE glossary_terms SET tenant_id = '{b}'", role="onechat_app", tenant=a)


def test_app_sees_and_bumps_only_its_own_tenant_row(db: Pg, two_tenants):
    a, b = two_tenants["A"], two_tenants["B"]
    assert db.run("SELECT id FROM tenants", role="onechat_app", tenant=a) == [[a]]
    db.run("UPDATE tenants SET kb_version = kb_version + 1", role="onechat_app", tenant=a)
    assert db.scalar(f"SELECT kb_version FROM tenants WHERE id = '{a}'", role="onechat_platform") == "2"
    assert db.scalar(f"SELECT kb_version FROM tenants WHERE id = '{b}'", role="onechat_platform") == "1"
    with pytest.raises(SqlError, match="permission denied"):
        db.run("UPDATE tenants SET status = 'suspended'", role="onechat_app", tenant=a)


def test_platform_role_sees_all_tenants(db: Pg, two_tenants):
    for table in TENANT_TABLES:
        assert db.scalar(f"SELECT count(DISTINCT tenant_id) FROM {table}", role="onechat_platform") == "2", table


def test_audit_log_is_append_only_and_tenant_scoped(db: Pg, two_tenants):
    a = two_tenants["A"]
    assert db.run("SELECT action FROM audit_log", role="onechat_app", tenant=a) == [["test.A"]]
    for role in ("onechat_app", "onechat_platform"):
        with pytest.raises(SqlError, match="permission denied"):
            db.run("UPDATE audit_log SET action = 'x'", role=role, tenant=a)
        with pytest.raises(SqlError, match="permission denied"):
            db.run("DELETE FROM audit_log", role=role, tenant=a)


def test_payment_records_are_append_only(db: Pg, two_tenants):
    a = two_tenants["A"]
    for role in ("onechat_app", "onechat_platform"):
        with pytest.raises(SqlError, match="permission denied"):
            db.run("UPDATE payment_records SET amount_minor = 0", role=role, tenant=a)


# ----------------------------------------------------------------------------- secrets
def _insert_key(db: Pg, provider: str) -> None:
    db.run(f"""INSERT INTO provider_keys (provider_id, label, ciphertext, nonce, wrapped_dek, kek_id, key_last4, fingerprint)
               VALUES ('{provider}', 'k', '\\x01', '\\x02', '\\x03', 'local-1', 'abcd', '\\x{uuid.uuid4().hex}')""",
           role="onechat_platform")


def test_key_material_is_readable_only_by_gateway(db: Pg, two_tenants):
    _insert_key(db, two_tenants["provider"])
    with pytest.raises(SqlError, match="permission denied"):
        db.run("SELECT ciphertext FROM provider_keys", role="onechat_platform")
    assert db.scalar("SELECT key_last4 FROM provider_keys LIMIT 1", role="onechat_platform") == "abcd"
    with pytest.raises(SqlError, match="permission denied"):
        db.run("SELECT id FROM provider_keys", role="onechat_app", tenant=two_tenants["A"])
    assert db.scalar("SELECT encode(ciphertext, 'hex') FROM provider_keys LIMIT 1", role="onechat_gateway") == "01"
    with pytest.raises(SqlError, match="permission denied"):
        db.run("SELECT key_last4 FROM provider_keys", role="onechat_gateway")
    with pytest.raises(SqlError, match="permission denied"):
        db.run("SELECT count(*) FROM tenants", role="onechat_gateway")


def test_app_cannot_read_password_hashes(db: Pg, two_tenants):
    with pytest.raises(SqlError, match="permission denied"):
        db.run("SELECT password_hash FROM users", role="onechat_app", tenant=two_tenants["A"])


# ----------------------------------------------------------------------------- business rules in the schema
def test_private_processing_requires_plan_and_private_profile(db: Pg, two_tenants):
    a = two_tenants["A"]
    with pytest.raises(SqlError, match="plan does not allow private processing|self-hosted embedding profile"):
        db.run(f"UPDATE tenants SET processing_mode = 'private' WHERE id = '{a}'", role="onechat_platform")
    db.run(f"UPDATE tenants SET plan_id = (SELECT id FROM plans WHERE code = 'enterprise') WHERE id = '{a}'", role="onechat_platform")
    with pytest.raises(SqlError, match="self-hosted embedding profile"):
        db.run(f"UPDATE tenants SET processing_mode = 'private' WHERE id = '{a}'", role="onechat_platform")
    db.run(f"""
      INSERT INTO embedding_profiles (name, backend, base_url, model_name, dimension, max_input_tokens, is_private)
        VALUES ('private-test', 'local_tei', 'http://embed:80', 'bge-m3', 1024, 8000, true);
      UPDATE tenants SET processing_mode = 'private',
             embedding_profile_id = (SELECT id FROM embedding_profiles WHERE name = 'private-test') WHERE id = '{a}';
    """, role="onechat_platform")
    assert db.scalar(f"SELECT processing_mode FROM tenants WHERE id = '{a}'", role="onechat_platform") == "private"
    # restore for other tests
    db.run(f"""UPDATE tenants SET processing_mode = 'standard', embedding_profile_id = '{two_tenants['profile']}',
               plan_id = (SELECT id FROM plans WHERE code = 'starter') WHERE id = '{a}'""", role="onechat_platform")


def test_hosted_profile_cannot_be_private(db: Pg, two_tenants):
    with pytest.raises(SqlError, match="check constraint"):
        db.run(f"""INSERT INTO embedding_profiles (name, backend, provider_id, model_name, dimension, max_input_tokens, is_private)
                   VALUES ('bad', 'hosted', '{two_tenants['provider']}', 'm', 768, 512, true)""", role="onechat_platform")


def test_active_tenant_needs_embedding_profile(db: Pg):
    with pytest.raises(SqlError, match="check constraint"):
        db.run("""INSERT INTO tenants (slug, name, status, plan_id)
                  VALUES ('no-profile', 'No profile', 'active', (SELECT id FROM plans WHERE code='free'))""",
               role="onechat_platform")
    db.run("""INSERT INTO tenants (slug, name, status, plan_id)
              VALUES ('pending-ok', 'Pending', 'pending', (SELECT id FROM plans WHERE code='free'))""", role="onechat_platform")
    db.run("DELETE FROM tenants WHERE slug = 'pending-ok'", role="onechat_platform")


def test_tenant_model_must_be_allowed_by_plan(db: Pg, two_tenants):
    a = two_tenants["A"]
    model = db.scalar(f"""INSERT INTO models (provider_id, model_name, display_name, context_window, max_output_tokens)
                          VALUES ('{two_tenants['provider']}', 'chat-test', 'Chat test', 128000, 4096) RETURNING id""",
                      role="onechat_platform")
    with pytest.raises(SqlError, match="not allowed by the tenant's plan"):
        db.run(f"INSERT INTO tenant_model_assignments (tenant_id, model_id, position) VALUES ('{a}', '{model}', 0)",
               role="onechat_platform")
    db.run(f"""INSERT INTO plan_model_policies (plan_id, model_id, position)
               VALUES ((SELECT id FROM plans WHERE code='starter'), '{model}', 0);
               INSERT INTO tenant_model_assignments (tenant_id, model_id, position) VALUES ('{a}', '{model}', 0);""",
           role="onechat_platform")
    assert db.scalar("SELECT count(*) FROM tenant_model_assignments", role="onechat_app", tenant=a) == "2"


def test_widget_key_format_and_slug_format(db: Pg, two_tenants):
    a = two_tenants["A"]
    with pytest.raises(SqlError, match="check constraint"):
        db.run(f"INSERT INTO widget_keys (tenant_id, public_key, name, allowed_origins) VALUES ('{a}', 'bad', 'x', '{{}}')",
               role="onechat_app", tenant=a)
    with pytest.raises(SqlError, match="check constraint"):
        db.run("INSERT INTO tenants (slug, name, plan_id) VALUES ('Bad Slug!', 'x', (SELECT id FROM plans LIMIT 1))",
               role="onechat_platform")


def test_one_active_settings_version(db: Pg, two_tenants):
    a = two_tenants["A"]
    with pytest.raises(SqlError, match="duplicate key"):
        db.run(f"INSERT INTO tenant_settings (tenant_id, version, data, is_active) VALUES ('{a}', 2, '{{}}', true)",
               role="onechat_app", tenant=a)


def test_0008_drops_free_text_prompts_and_downgrade_restores_them(admin: Pg):
    from onechat.db import schema_0008
    name = "onechat_sql0008_" + uuid.uuid4().hex[:8]
    admin.run(f"CREATE DATABASE {name};")
    pg = Pg(f"{admin.dsn} dbname={name}")
    try:
        migrate_up(pg)
        assert pg.scalar("SELECT to_regclass('public.prompts') IS NULL") == "t"
        assert pg.scalar("SELECT count(*) FROM information_schema.columns WHERE table_name = 'plans' "
                         "AND column_name = 'allows_custom_prompt'") == "0"
        pg.run(schema_0008.DOWNGRADE)
        assert pg.scalar("SELECT relforcerowsecurity FROM pg_class WHERE relname = 'prompts'") == "t"
        assert pg.scalar("SELECT allows_custom_prompt FROM plans WHERE code = 'enterprise'") == "t"
        pg.run(schema_0008.UPGRADE)
        assert pg.scalar("SELECT to_regclass('public.prompts') IS NULL") == "t"
    finally:
        admin.run(f"DROP DATABASE IF EXISTS {name} WITH (FORCE);")


def test_0003_gate_columns_constraint_and_step_down(db: Pg):
    from onechat.db import schema_0003
    db.run("""INSERT INTO embedding_profiles (name, backend, base_url, model_name, dimension, max_input_tokens, is_private)
              VALUES ('gate-test', 'local_tei', 'http://embed', 'm', 64, 512, true)""")
    db.run("UPDATE embedding_profiles SET gate_tau_low = 0.4, gate_tau_high = 0.7 WHERE name = 'gate-test'")
    for bad in ("gate_tau_low = 0.8, gate_tau_high = 0.7", "gate_tau_low = 0.4, gate_tau_high = NULL",
                "gate_tau_low = 1.5, gate_tau_high = 1.6"):
        with pytest.raises(SqlError, match="embedding_profiles_gate_pair"):
            db.run(f"UPDATE embedding_profiles SET {bad} WHERE name = 'gate-test'")
    db.run(schema_0003.DOWNGRADE)
    cols = "SELECT count(*) FROM information_schema.columns WHERE table_name = 'embedding_profiles' AND column_name LIKE 'gate_%'"
    assert db.scalar(cols) == "0"
    db.run(schema_0003.UPGRADE)
    assert db.scalar(cols) == "4"
    db.run("DELETE FROM embedding_profiles WHERE name = 'gate-test'")


def test_0004_web_source_limits_and_step_down(db: Pg, two_tenants):
    from onechat.db import schema_0004
    a = two_tenants["A"]
    for bad in ("max_pages = 0", "max_depth = 11", "recrawl_interval = interval '5 minutes'"):
        with pytest.raises(SqlError, match="web_sources_(limits|interval)"):
            db.run(f"UPDATE web_sources SET {bad}", role="onechat_app", tenant=a)
    db.run("UPDATE web_sources SET recrawl_interval = interval '1 day'", role="onechat_app", tenant=a)
    db.run(schema_0004.DOWNGRADE)
    cols = "SELECT count(*) FROM information_schema.columns WHERE table_name = 'tenants' AND column_name = 'index_embedding_profile_id'"
    assert db.scalar(cols) == "0"
    db.run(schema_0004.UPGRADE)
    assert db.scalar(cols) == "1"


def test_0005_cache_thresholds_and_step_down(db: Pg):
    from onechat.db import schema_0005
    db.run("""INSERT INTO embedding_profiles (name, backend, base_url, model_name, dimension, max_input_tokens, is_private)
              VALUES ('tau-test', 'local_tei', 'http://embed', 'm', 64, 512, true)""")
    db.run("UPDATE embedding_profiles SET cache_tau_faq = 0.9, cache_tau_l2 = 0.96 WHERE name = 'tau-test'")
    with pytest.raises(SqlError, match="cache_tau"):
        db.run("UPDATE embedding_profiles SET cache_tau_l2 = 0.2 WHERE name = 'tau-test'")
    db.run("DELETE FROM embedding_profiles WHERE name = 'tau-test'")
    db.run(schema_0005.DOWNGRADE)
    cols = "SELECT count(*) FROM information_schema.columns WHERE table_name = 'usage_daily' AND column_name = 'saved_tokens'"
    assert db.scalar(cols) == "0"
    db.run(schema_0005.UPGRADE)
    assert db.scalar(cols) == "1"


def test_0006_message_metrics_and_step_down(db: Pg):
    from onechat.db import schema_0006
    cols = "SELECT count(*) FROM information_schema.columns WHERE table_name = 'messages' AND column_name IN " \
           "('latency_ms','first_token_ms','tokens_in','tokens_out','cost_micros','channel')"
    assert db.scalar(cols) == "6"
    db.run(schema_0006.DOWNGRADE)
    assert db.scalar(cols) == "0"
    db.run(schema_0006.UPGRADE)
    assert db.scalar(cols) == "6"
