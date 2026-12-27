"""seller_images

The invoice logo and signature move from files on disk into the database, one row per version,
so every invoice and credit note keeps printing the images it was issued with:

- ``current``: the version new documents use (one per kind).
- ``used``: an issued document refers to it, so replacing or deleting it keeps the row (``current``
  false) instead of removing it. Unused versions are removed straight away.

No endpoint returns the image bytes; they are only drawn into PDFs. Images uploaded as files before
this revision (under ``PRIVATE_FILES_DIR``) are not imported: upload them again.

Revision ID: p6e7f8a9b0c1
Revises: o5d6e7f8a9b0
Create Date: 2026-12-08 10:00:00.000000

"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "p6e7f8a9b0c1"
down_revision = "o5d6e7f8a9b0"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "seller_images",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("png", sa.LargeBinary(), nullable=False),
        sa.Column("current", sa.Boolean(), nullable=False),
        sa.Column("used", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_seller_images_kind", "seller_images", ["kind", "current"])


def downgrade() -> None:
    op.drop_index("ix_seller_images_kind", table_name="seller_images")
    op.drop_table("seller_images")
