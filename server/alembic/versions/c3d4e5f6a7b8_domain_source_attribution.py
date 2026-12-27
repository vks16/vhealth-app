"""domain_source_attribution

Revision ID: c3d4e5f6a7b8
Revises: b2c3d4e5f6a7
Create Date: 2026-11-29 21:00:00.000000

"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "c3d4e5f6a7b8"
down_revision = "b2c3d4e5f6a7"
branch_labels = None
depends_on = None

TABLES = ["meal_logs", "exercise_logs", "body_metric_logs", "habit_logs"]


def upgrade() -> None:
    for table in TABLES:
        op.add_column(table, sa.Column("source_app_id", sa.Integer(), nullable=True))
        op.add_column(table, sa.Column("source_org_id", sa.Integer(), nullable=True))


def downgrade() -> None:
    for table in TABLES:
        op.drop_column(table, "source_org_id")
        op.drop_column(table, "source_app_id")
