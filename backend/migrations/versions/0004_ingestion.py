"""ingestion and crawling: live-index embedding profile, crawl bookkeeping

Revision ID: 0004_ingestion
Revises: 0003_gate_calibration
"""
from onechat.db import schema_0004
from onechat.db.migration_sql import run_sql

revision = "0004_ingestion"
down_revision = "0003_gate_calibration"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql(schema_0004.UPGRADE)


def downgrade() -> None:
    run_sql(schema_0004.DOWNGRADE)
