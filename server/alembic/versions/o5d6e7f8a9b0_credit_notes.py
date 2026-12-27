"""credit_notes

GST credit notes: an issued invoice is never changed or deleted; a refund or correction is
a credit note against it (CGST Act s.34) with its own number series.

- ``number`` ``VHCN/26-27/00001``; ``(financial_year, sequence)`` unique like invoices.
- ``amount`` is the total credited (tax included), ``tax`` the GST part.
- ``document_json``: everything the PDF prints, frozen when issued.

Revision ID: o5d6e7f8a9b0
Revises: n4c5d6e7f8a9
Create Date: 2026-12-07 14:00:00.000000

"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "o5d6e7f8a9b0"
down_revision = "n4c5d6e7f8a9"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("credit_notes") as batch_op:
        batch_op.add_column(sa.Column("number", sa.String(32), nullable=True))
        batch_op.add_column(sa.Column("financial_year", sa.String(7), nullable=True))
        batch_op.add_column(sa.Column("sequence", sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column("tax", sa.Integer(), nullable=False, server_default="0"))
        batch_op.add_column(sa.Column("document_json", sa.JSON(), nullable=True))
        batch_op.add_column(sa.Column("created_by_user_id", sa.Integer(), nullable=True))
        batch_op.create_foreign_key("fk_credit_notes_user", "users", ["created_by_user_id"], ["id"], ondelete="SET NULL")
        batch_op.create_unique_constraint("uq_credit_notes_number", ["financial_year", "sequence"])
        batch_op.create_index("ix_credit_notes_invoice", ["invoice_id"])


def downgrade() -> None:
    with op.batch_alter_table("credit_notes") as batch_op:
        batch_op.drop_index("ix_credit_notes_invoice")
        batch_op.drop_constraint("uq_credit_notes_number", type_="unique")
        batch_op.drop_constraint("fk_credit_notes_user", type_="foreignkey")
        for column in ("created_by_user_id", "document_json", "tax", "sequence", "financial_year", "number"):
            batch_op.drop_column(column)
