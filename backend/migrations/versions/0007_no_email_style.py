"""no email: drop the outbox, admin-issued temporary passwords, prompt style labels

Revision ID: 0007_no_email_style
Revises: 0006_analytics
"""
from onechat.db import schema_0007
from onechat.db.migration_sql import run_sql

revision = "0007_no_email_style"
down_revision = "0006_analytics"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql(schema_0007.UPGRADE)


def downgrade() -> None:
    run_sql(schema_0007.DOWNGRADE)
