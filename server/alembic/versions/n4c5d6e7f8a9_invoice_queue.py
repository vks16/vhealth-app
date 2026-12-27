"""invoice_queue

GST invoices for paid orders. Every paid order with an amount gets one ``invoices`` row,
first ``queued`` (no number yet), then ``issued`` by the worker with the next number of the financial
year and a frozen copy of everything printed (``document_json``), from which the PDF is rebuilt on
each download.

- ``order_id`` unique: one invoice per order.
- ``(financial_year, sequence)`` unique: numbers are never reused within a year (CGST Rule 46(b)).
  Queued rows have both NULL, which never collide.
- ``last_error`` / ``attempted_at``: why a queued invoice couldn't be issued yet, shown to the admin.

Orders already paid before this revision are queued too, so every payment ends up invoiced.

Revision ID: n4c5d6e7f8a9
Revises: m3b4c5d6e7f8
Create Date: 2026-12-07 10:00:00.000000

"""
from __future__ import annotations

from datetime import datetime, timezone

from alembic import op
import sqlalchemy as sa

revision = "n4c5d6e7f8a9"
down_revision = "m3b4c5d6e7f8"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("invoices") as batch_op:
        batch_op.add_column(sa.Column("order_id", sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column("financial_year", sa.String(7), nullable=True))
        batch_op.add_column(sa.Column("sequence", sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column("document_json", sa.JSON(), nullable=True))
        batch_op.add_column(sa.Column("last_error", sa.Text(), nullable=True))
        batch_op.add_column(sa.Column("attempted_at", sa.DateTime(timezone=True), nullable=True))
        batch_op.create_foreign_key("fk_invoices_order", "orders", ["order_id"], ["id"], ondelete="RESTRICT")
        batch_op.create_unique_constraint("uq_invoices_order", ["order_id"])
        batch_op.create_unique_constraint("uq_invoices_number", ["financial_year", "sequence"])

    # Queue an invoice for every order paid so far (₹0 orders get none).
    op.get_bind().execute(sa.text(
        "INSERT INTO invoices (order_id, subscription_id, billing_account_id, provider, status, currency, "
        "subtotal, tax, total, amount_paid, amount_due, paid_at, metadata_json, created_at) "
        "SELECT o.id, o.subscription_id, b.id, COALESCE(o.method, 'manual'), 'queued', o.currency, "
        "0, 0, o.amount, o.amount, 0, o.paid_at, '{}', :now "
        "FROM orders o JOIN billing_accounts b ON b.id = ("
        "  SELECT min(b2.id) FROM billing_accounts b2 WHERE b2.owner_type = o.owner_type AND b2.owner_id = o.owner_id) "
        "WHERE o.status = 'paid' AND o.amount > 0"
    ), {"now": datetime.now(timezone.utc)})


def downgrade() -> None:
    op.get_bind().execute(sa.text("DELETE FROM invoices WHERE order_id IS NOT NULL"))
    with op.batch_alter_table("invoices") as batch_op:
        batch_op.drop_constraint("uq_invoices_number", type_="unique")
        batch_op.drop_constraint("uq_invoices_order", type_="unique")
        batch_op.drop_constraint("fk_invoices_order", type_="foreignkey")
        for column in ("attempted_at", "last_error", "document_json", "sequence", "financial_year", "order_id"):
            batch_op.drop_column(column)
