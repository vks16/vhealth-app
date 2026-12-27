"""coupon_allowed_emails

A coupon can be limited to named email addresses, e.g. a 100%-off trial code for
one customer. Empty list = anyone.

Revision ID: g7b8c9d0e1f2
Revises: f6a7b8c9d0e1
Create Date: 2026-12-02 10:00:00.000000

"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "g7b8c9d0e1f2"
down_revision = "f6a7b8c9d0e1"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("coupon_versions", sa.Column("allowed_emails_json", sa.JSON(), nullable=False, server_default=sa.text("'[]'")))


def downgrade() -> None:
    with op.batch_alter_table("coupon_versions") as batch_op:
        batch_op.drop_column("allowed_emails_json")
