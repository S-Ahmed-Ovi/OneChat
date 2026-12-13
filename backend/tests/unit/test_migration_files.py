"""Alembic migrations must hand their SQL to the driver with no parameters (see onechat/db/migration_sql.py)."""
import sys
import types
from pathlib import Path

VERSIONS = Path(__file__).resolve().parents[2] / "migrations" / "versions"


def test_every_migration_uses_run_sql():
    files = sorted(VERSIONS.glob("0*.py"))
    assert len(files) >= 8
    for f in files:
        text = f.read_text(encoding="utf-8")
        assert "exec_driver_sql" not in text and "op.execute" not in text, f.name
        assert text.count("run_sql(") == 2, f.name           # upgrade and downgrade


def test_run_sql_passes_no_parameters(monkeypatch):
    calls = []

    class Bind:
        def exec_driver_sql(self, sql, parameters=None, execution_options=None):
            calls.append((sql, parameters, execution_options))

    fake_alembic = types.ModuleType("alembic")
    fake_alembic.op = types.SimpleNamespace(get_bind=lambda: Bind())
    monkeypatch.setitem(sys.modules, "alembic", fake_alembic)
    from onechat.db.migration_sql import run_sql
    run_sql("SELECT format('%I', 'x'); SELECT 2;")
    assert calls == [("SELECT format('%I', 'x'); SELECT 2;", None, {"no_parameters": True})]
