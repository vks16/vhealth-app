"""drop_local_sqlite

The local_sqlite storage mode kept a SQLite file per user on the platform's own disk,
outside every storage cap. Accounts still on it move to the
platform database; data in their old files is not copied (pre-launch: QA accounts only).

Revision ID: d4e5f6a7b8c9
Revises: c3d4e5f6a7b8
Create Date: 2026-12-01 12:00:00.000000

"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "d4e5f6a7b8c9"
down_revision = "c3d4e5f6a7b8"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("UPDATE user_storage_settings SET storage_mode = 'platform' WHERE storage_mode = 'local_sqlite'")
    with op.batch_alter_table("user_storage_settings") as batch_op:
        batch_op.drop_constraint("ck_storage_mode", type_="check")
        batch_op.create_check_constraint("ck_storage_mode", "storage_mode IN ('platform','remote_sql')")
        batch_op.drop_column("local_sqlite_path")


def downgrade() -> None:
    with op.batch_alter_table("user_storage_settings") as batch_op:
        batch_op.add_column(sa.Column("local_sqlite_path", sa.String(length=1024), nullable=True))
        batch_op.drop_constraint("ck_storage_mode", type_="check")
        batch_op.create_check_constraint("ck_storage_mode", "storage_mode IN ('platform','local_sqlite','remote_sql')")
