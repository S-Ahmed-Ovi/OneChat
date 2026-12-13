"""seed default plans and data-processing notice v1

Revision ID: 0002_seed_defaults
Revises: 0001_initial
"""
from onechat.db import schema_0002
from onechat.db.migration_sql import run_sql

revision = "0002_seed_defaults"
down_revision = "0001_initial"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql(schema_0002.UPGRADE)


def downgrade() -> None:
    run_sql(schema_0002.DOWNGRADE)
