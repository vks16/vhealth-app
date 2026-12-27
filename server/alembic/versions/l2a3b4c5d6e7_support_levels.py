"""support_levels

Two-level support: ``support_tickets.level`` says who answers a ticket, the organization
behind an app ("organization", for tickets end users raise about an app) or VHealth staff
("platform"). ``escalated_at`` is set when an organization hands an end user's ticket to the
platform. Every existing ticket is a platform ticket.

Revision ID: l2a3b4c5d6e7
Revises: k1f2a3b4c5d6
Create Date: 2026-12-05 10:00:00.000000

"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "l2a3b4c5d6e7"
down_revision = "k1f2a3b4c5d6"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("support_tickets", sa.Column("level", sa.String(16), nullable=False, server_default="platform"))
    op.add_column("support_tickets", sa.Column("escalated_at", sa.DateTime(timezone=True), nullable=True))
    op.create_index("ix_support_tickets_level", "support_tickets", ["level"])


def downgrade() -> None:
    op.drop_index("ix_support_tickets_level", table_name="support_tickets")
    with op.batch_alter_table("support_tickets") as batch_op:
        batch_op.drop_column("escalated_at")
        batch_op.drop_column("level")
