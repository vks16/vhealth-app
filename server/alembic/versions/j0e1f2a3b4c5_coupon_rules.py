"""coupon_rules

Coupon rules:

- add ``max_discount`` (cap for percent coupons), ``max_per_customer`` (default 1),
  ``new_customers_only`` and ``allowed_user_ids_json`` (picked accounts) to ``coupon_versions``;
- every coupon has one currency (existing ones without a currency become INR);
- one use = one order, so ``duration``/``duration_months`` go; the email allow-list becomes
  account ids (addresses without an account are dropped);
- uses per customer can be more than one, so the once-only unique constraints on
  ``coupon_redemptions`` go (the limit is enforced in ``coupon_service.redeem`` under a row lock).

Revision ID: j0e1f2a3b4c5
Revises: i9d0e1f2a3b4
Create Date: 2026-12-03 10:00:00.000000

"""
from __future__ import annotations

import json

from alembic import op
import sqlalchemy as sa

revision = "j0e1f2a3b4c5"
down_revision = "i9d0e1f2a3b4"
branch_labels = None
depends_on = None


def _as_list(value):
    """JSON columns come back as text on SQLite and as Python lists on Postgres."""
    if value is None:
        return []
    return json.loads(value) if isinstance(value, str) else list(value)


def upgrade() -> None:
    op.add_column("coupon_versions", sa.Column("max_discount", sa.Integer(), nullable=True))
    op.add_column("coupon_versions", sa.Column("max_per_customer", sa.Integer(), nullable=False, server_default=sa.text("1")))
    op.add_column("coupon_versions", sa.Column("new_customers_only", sa.Boolean(), nullable=False, server_default=sa.text("false")))
    op.add_column("coupon_versions", sa.Column("allowed_user_ids_json", sa.JSON(), nullable=False, server_default=sa.text("'[]'")))

    bind = op.get_bind()
    for version_id, emails in bind.execute(sa.text("SELECT id, allowed_emails_json FROM coupon_versions")).fetchall():
        wanted = [e.lower() for e in _as_list(emails)]
        if not wanted:
            continue
        ids = sorted(uid for uid, email in bind.execute(sa.text("SELECT id, email FROM users")).fetchall()
                     if email and email.lower() in wanted)
        bind.execute(sa.text("UPDATE coupon_versions SET allowed_user_ids_json = :ids WHERE id = :id"),
                     {"ids": json.dumps(ids), "id": version_id})
    bind.execute(sa.text("UPDATE coupon_versions SET currency = 'inr' WHERE currency IS NULL"))

    with op.batch_alter_table("coupon_versions") as batch_op:
        batch_op.drop_column("duration")
        batch_op.drop_column("duration_months")
        batch_op.drop_column("allowed_emails_json")
    with op.batch_alter_table("coupon_redemptions") as batch_op:
        batch_op.drop_constraint("uq_coupon_redemption_org", type_="unique")
        batch_op.drop_constraint("uq_coupon_redemption_user", type_="unique")


def downgrade() -> None:
    with op.batch_alter_table("coupon_redemptions") as batch_op:
        batch_op.create_unique_constraint("uq_coupon_redemption_user", ["coupon_version_id", "user_id"])
        batch_op.create_unique_constraint("uq_coupon_redemption_org", ["coupon_version_id", "org_id"])
    op.add_column("coupon_versions", sa.Column("duration", sa.String(16), nullable=False, server_default="once"))
    op.add_column("coupon_versions", sa.Column("duration_months", sa.Integer(), nullable=True))
    op.add_column("coupon_versions", sa.Column("allowed_emails_json", sa.JSON(), nullable=False, server_default=sa.text("'[]'")))
    with op.batch_alter_table("coupon_versions") as batch_op:
        batch_op.drop_column("allowed_user_ids_json")
        batch_op.drop_column("new_customers_only")
        batch_op.drop_column("max_per_customer")
        batch_op.drop_column("max_discount")
