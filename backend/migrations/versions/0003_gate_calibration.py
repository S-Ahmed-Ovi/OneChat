"""calibrated confidence-gate thresholds per embedding profile

Revision ID: 0003_gate_calibration
Revises: 0002_seed_defaults
"""
from onechat.db import schema_0003
from onechat.db.migration_sql import run_sql

revision = "0003_gate_calibration"
down_revision = "0002_seed_defaults"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql(schema_0003.UPGRADE)


def downgrade() -> None:
    run_sql(schema_0003.DOWNGRADE)
