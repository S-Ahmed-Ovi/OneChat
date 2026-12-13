"""caching: semantic thresholds per embedding profile, cache counters in usage_daily

Revision ID: 0005_caching
Revises: 0004_ingestion
"""
from onechat.db import schema_0005
from onechat.db.migration_sql import run_sql

revision = "0005_caching"
down_revision = "0004_ingestion"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql(schema_0005.UPGRADE)


def downgrade() -> None:
    run_sql(schema_0005.DOWNGRADE)
