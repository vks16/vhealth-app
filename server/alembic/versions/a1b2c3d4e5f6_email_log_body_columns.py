"""email_log_body_columns

Revision ID: a1b2c3d4e5f6
Revises: 979f435d6fe5
Create Date: 2026-11-29 18:00:00.000000

"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "a1b2c3d4e5f6"
down_revision = "979f435d6fe5"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("email_log", sa.Column("body_text", sa.Text(), nullable=True))
    op.add_column("email_log", sa.Column("body_html", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("email_log", "body_html")
    op.drop_column("email_log", "body_text")
