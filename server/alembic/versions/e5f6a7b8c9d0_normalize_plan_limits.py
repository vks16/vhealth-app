"""normalize_plan_limits

One vocabulary for plan limits (app/core/limits.py). The personal plans
seeded by b2c3d4e5f6a7 used their own keys; rename them, and give the seeded developer plans an
apps-per-organization limit (Free 2, Launch 5, Scale unlimited). Values are unchanged.

Revision ID: e5f6a7b8c9d0
Revises: d4e5f6a7b8c9
Create Date: 2026-12-01 15:00:00.000000

"""
from __future__ import annotations

import json

from alembic import op
import sqlalchemy as sa

revision = "e5f6a7b8c9d0"
down_revision = "d4e5f6a7b8c9"
branch_labels = None
depends_on = None

MB = 1024 * 1024
PERSONAL_RENAMES = {"rest_per_day": "rest_requests_day", "mcp_per_month": "mcp_calls_month", "llm_parses": "ai_credits_month"}
DEVELOPER_APPS = {"dev_free": 2, "launch": 5, "scale": None}


def _rows(conn):
    return conn.execute(sa.text(
        "SELECT pv.id, pv.limits_json, p.code, p.audience FROM plan_versions pv JOIN plans p ON p.id = pv.plan_id"
    )).fetchall()


def _save(conn, pv_id: int, limits: dict) -> None:
    conn.execute(sa.text("UPDATE plan_versions SET limits_json = :v WHERE id = :id"), {"v": json.dumps(limits), "id": pv_id})


def _load(raw) -> dict:
    return json.loads(raw) if isinstance(raw, str) else dict(raw or {})


def upgrade() -> None:
    conn = op.get_bind()
    for pv_id, raw, code, audience in _rows(conn):
        limits = _load(raw)
        new = dict(limits)
        for old, key in PERSONAL_RENAMES.items():
            if old in new:
                new[key] = new.pop(old)
        if "storage_mb" in new:
            new["storage_bytes"] = int(new.pop("storage_mb")) * MB
        if audience == "developer" and code in DEVELOPER_APPS and "apps" not in new:
            new["apps"] = DEVELOPER_APPS[code]
        if new != limits:
            _save(conn, pv_id, new)


def downgrade() -> None:
    conn = op.get_bind()
    for pv_id, raw, code, audience in _rows(conn):
        limits = _load(raw)
        new = dict(limits)
        if audience == "personal":
            for old, key in PERSONAL_RENAMES.items():
                if key in new:
                    new[old] = new.pop(key)
            if "storage_bytes" in new and new["storage_bytes"] is not None:
                new["storage_mb"] = int(new.pop("storage_bytes")) // MB
        if audience == "developer" and code in DEVELOPER_APPS:
            new.pop("apps", None)
        if new != limits:
            _save(conn, pv_id, new)
