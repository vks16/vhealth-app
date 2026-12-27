"""plan_visibility

Plans can be private: hidden from the pricing page and plan lists, and sold only to the
email addresses listed. Existing plans stay public.

Revision ID: f6a7b8c9d0e1
Revises: e5f6a7b8c9d0
Create Date: 2026-12-01 18:00:00.000000

"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "f6a7b8c9d0e1"
down_revision = "e5f6a7b8c9d0"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("plans", sa.Column("visibility", sa.String(length=16), nullable=False, server_default="public"))
    op.add_column("plans", sa.Column("allowed_emails_json", sa.JSON(), nullable=False, server_default=sa.text("'[]'")))


def downgrade() -> None:
    with op.batch_alter_table("plans") as batch_op:
        batch_op.drop_column("allowed_emails_json")
        batch_op.drop_column("visibility")
