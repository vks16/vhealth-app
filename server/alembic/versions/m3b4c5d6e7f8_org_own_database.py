"""org_own_database

An organization's own database: ``organizations.database_url_encrypted`` holds the
encrypted URL an admin set for a Scale/Enterprise organization. When set, health data written through the
organization's apps lives there; identity stays on the platform. NULL = platform storage.

Revision ID: m3b4c5d6e7f8
Revises: l2a3b4c5d6e7
Create Date: 2026-12-06 10:00:00.000000

"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "m3b4c5d6e7f8"
down_revision = "l2a3b4c5d6e7"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("organizations", sa.Column("database_url_encrypted", sa.Text(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("organizations") as batch_op:
        batch_op.drop_column("database_url_encrypted")
