"""order_renewals

Renewal orders: ``orders.renews_subscription_id`` names the live subscription a
renewal extends by one period when it's paid. Empty on every existing order (they all started a
subscription).

Revision ID: k1f2a3b4c5d6
Revises: j0e1f2a3b4c5
Create Date: 2026-12-04 10:00:00.000000

"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "k1f2a3b4c5d6"
down_revision = "j0e1f2a3b4c5"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("orders", sa.Column("renews_subscription_id", sa.Integer(), nullable=True))
    op.create_index("ix_orders_renews", "orders", ["renews_subscription_id"])


def downgrade() -> None:
    op.drop_index("ix_orders_renews", table_name="orders")
    with op.batch_alter_table("orders") as batch_op:
        batch_op.drop_column("renews_subscription_id")
