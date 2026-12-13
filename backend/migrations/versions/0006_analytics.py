"""per-message latency, tokens and cost for tenant analytics

Revision ID: 0006_analytics
Revises: 0005_caching
"""
from onechat.db import schema_0006
from onechat.db.migration_sql import run_sql

revision = "0006_analytics"
down_revision = "0005_caching"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql(schema_0006.UPGRADE)


def downgrade() -> None:
    run_sql(schema_0006.DOWNGRADE)
