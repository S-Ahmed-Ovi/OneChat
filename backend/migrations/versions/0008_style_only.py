"""assistant style only: drop the free-text prompt table and the plan switch for it

Revision ID: 0008_style_only
Revises: 0007_no_email_style
"""
from onechat.db import schema_0008
from onechat.db.migration_sql import run_sql

revision = "0008_style_only"
down_revision = "0007_no_email_style"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql(schema_0008.UPGRADE)


def downgrade() -> None:
    run_sql(schema_0008.DOWNGRADE)
