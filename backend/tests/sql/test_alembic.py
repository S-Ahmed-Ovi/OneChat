"""Runs the real `alembic upgrade head` / `downgrade base` through SQLAlchemy and psycopg 3, as the migrate container
does. tests/sql otherwise applies the SQL with psql, which does not go through the driver."""
import os
import uuid
from pathlib import Path
from urllib.parse import quote

import pytest

from .conftest import Pg

alembic_command = pytest.importorskip("alembic.command")
alembic_config = pytest.importorskip("alembic.config")
pytest.importorskip("psycopg")
pytest.importorskip("sqlalchemy")

BACKEND = Path(__file__).resolve().parents[2]


def _url(dsn: str, dbname: str) -> str:
    kv = dict(part.split("=", 1) for part in dsn.split())
    user, pw = quote(kv.get("user", "postgres")), quote(kv.get("password", ""))
    auth = f"{user}:{pw}@" if pw else f"{user}@"
    host, port = kv.get("host", "localhost"), kv.get("port", "5432")
    if host.startswith("/"):
        return f"postgresql+asyncpg://{auth}/{dbname}?host={quote(host)}&port={port}"
    return f"postgresql+asyncpg://{auth}{host}:{port}/{dbname}"


def test_alembic_upgrade_and_downgrade_through_psycopg(admin: Pg, monkeypatch):
    from onechat.core import config
    name = "onechat_alembic_" + uuid.uuid4().hex[:8]
    admin.run(f"CREATE DATABASE {name};")
    try:
        monkeypatch.setenv("ONECHAT_DB_OWNER_URL", _url(admin.dsn, name))
        config.get_settings.cache_clear()
        cfg = alembic_config.Config(str(BACKEND / "alembic.ini"))
        cfg.set_main_option("script_location", str(BACKEND / "migrations"))
        cwd = os.getcwd()
        os.chdir(BACKEND)
        try:
            alembic_command.upgrade(cfg, "head")
            db = Pg(f"{admin.dsn} dbname={name}")
            assert db.scalar("SELECT version_num FROM alembic_version") == "0008_style_only"
            assert db.scalar("SELECT relforcerowsecurity FROM pg_class WHERE relname = 'documents'") == "t"
            alembic_command.downgrade(cfg, "base")
            assert db.scalar("SELECT count(*) FROM pg_tables WHERE schemaname = 'public' AND tablename = 'documents'") == "0"
        finally:
            os.chdir(cwd)
    finally:
        config.get_settings.cache_clear()
        admin.run(f"DROP DATABASE IF EXISTS {name} WITH (FORCE);")
