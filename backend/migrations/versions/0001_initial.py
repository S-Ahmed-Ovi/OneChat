"""initial schema: tables, enums, triggers, roles, RLS

Revision ID: 0001_initial
Revises:
"""
from onechat.db import schema_0001
from onechat.db.migration_sql import run_sql

revision = "0001_initial"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql(schema_0001.UPGRADE)


def downgrade() -> None:
    run_sql(schema_0001.DOWNGRADE)
