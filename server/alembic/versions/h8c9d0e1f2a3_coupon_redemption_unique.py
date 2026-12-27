"""coupon_redemption_unique

Once per person and once per organization per coupon, enforced by the database so two simultaneous
checkouts can't both redeem. NULL org_id (personal plans) doesn't collide.

Revision ID: h8c9d0e1f2a3
Revises: g7b8c9d0e1f2
Create Date: 2026-12-02 12:00:00.000000

"""
from __future__ import annotations

from alembic import op

revision = "h8c9d0e1f2a3"
down_revision = "g7b8c9d0e1f2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("coupon_redemptions") as batch_op:
        batch_op.create_unique_constraint("uq_coupon_redemption_user", ["coupon_version_id", "user_id"])
        batch_op.create_unique_constraint("uq_coupon_redemption_org", ["coupon_version_id", "org_id"])


def downgrade() -> None:
    with op.batch_alter_table("coupon_redemptions") as batch_op:
        batch_op.drop_constraint("uq_coupon_redemption_org", type_="unique")
        batch_op.drop_constraint("uq_coupon_redemption_user", type_="unique")
