"""Alembic environment. Migrations are plain SQL (onechat/db/schema_*.py) executed as the database owner."""
from __future__ import annotations

from alembic import context
from sqlalchemy import create_engine, pool

from onechat.core.config import get_settings


def owner_url() -> str:
    url = get_settings().db_owner_url
    # Migrations use the synchronous psycopg driver: multi-statement DDL runs unchanged and nothing is parsed
    # for bind parameters.
    return url.replace("postgresql+asyncpg://", "postgresql+psycopg://")


def run_migrations_offline() -> None:
    context.configure(url=owner_url(), literal_binds=True, dialect_opts={"paramstyle": "named"})
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    engine = create_engine(owner_url(), poolclass=pool.NullPool)
    with engine.connect() as connection:
        context.configure(connection=connection, transaction_per_migration=True)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
