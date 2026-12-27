"""The upgrade path of a populated older database: from the baseline revision to head and back.

Runs on SQLite by default and on Postgres when TEST_DATABASE_URL is set (CI does both).
"""
from __future__ import annotations

import json

from datetime import datetime, timezone
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, select, text

from app.core.config import get_settings
from app.db.session import build_byo_domain_metadata, dispose_all_engines, ensure_byo_schema
from tests.conftest import SERVER_ROOT, TEST_DATABASE_URL, reset_test_database

BASELINE = "0001_initial_schema"  # the first revision

USERS = [
    ("admin@example.com", True, "premium"),
    ("cap@example.com", False, "capacity"),
    ("free@example.com", False, "free"),
]


@pytest.fixture()
def db_url(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    url = TEST_DATABASE_URL or f"sqlite:///{tmp_path / 'migrations.db'}"
    if TEST_DATABASE_URL:
        reset_test_database(url)
    monkeypatch.setenv("DATABASE_URL", url)
    get_settings.cache_clear()
    yield url
    dispose_all_engines()
    get_settings.cache_clear()


def test_populated_baseline_upgrades_to_head_and_back(db_url: str):
    cfg = Config(str(SERVER_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(SERVER_ROOT / "alembic"))
    command.upgrade(cfg, BASELINE)

    engine = create_engine(db_url)
    now = datetime.now(timezone.utc).isoformat()
    with engine.begin() as conn:
        for email, is_admin, tier in USERS:
            conn.execute(text(
                "INSERT INTO users (email, password_hash, full_name, timezone, unit_system, is_active, "
                "is_admin, plan_tier, created_at, updated_at) "
                "VALUES (:email, 'x', 'Seed', 'UTC', 'metric', :active, :is_admin, :tier, :now, :now)"
            ), {"email": email, "active": True, "is_admin": is_admin, "tier": tier, "now": now})
        conn.execute(text(
            "INSERT INTO meal_logs (user_id, entry_source, client_channel, eaten_at, parse_status, "
            "created_at, updated_at) "
            "SELECT id, 'structured', 'api', :now, 'manual', :now, :now FROM users WHERE email = 'free@example.com'"
        ), {"now": now})
        conn.execute(text(
            "INSERT INTO user_storage_settings (user_id, storage_mode, local_sqlite_path, updated_at) "
            "SELECT id, 'local_sqlite', '/app/data/byo_sqlite/u.db', :now FROM users WHERE email = 'free@example.com'"
        ), {"now": now})

    command.upgrade(cfg, "head")

    with engine.connect() as conn:
        subs = conn.execute(text(
            "SELECT u.email, u.status, p.code FROM users u "
            "JOIN subscriptions s ON s.owner_type = 'user' AND s.owner_id = u.id "
            "JOIN plan_versions pv ON pv.id = s.plan_version_id "
            "JOIN plans p ON p.id = pv.plan_id ORDER BY u.email"
        )).all()
        owners = conn.execute(text(
            "SELECT u.email FROM user_roles r JOIN users u ON u.id = r.user_id WHERE r.role = 'platform_owner'"
        )).scalars().all()
        meal_source = conn.execute(text("SELECT source_app_id FROM meal_logs")).scalar_one()
        storage_mode = conn.execute(text("SELECT storage_mode FROM user_storage_settings")).scalar_one()
        free_limits = conn.execute(text(
            "SELECT pv.limits_json FROM plan_versions pv JOIN plans p ON p.id = pv.plan_id "
            "WHERE p.code = 'free' AND p.audience = 'personal'"
        )).scalar_one()
    assert [tuple(r) for r in subs] == [(email, "active", tier) for email, _, tier in USERS]
    assert owners == ["admin@example.com"]
    assert meal_source is None
    assert storage_mode == "platform"  # local_sqlite accounts moved to the platform database
    free_limits = json.loads(free_limits) if isinstance(free_limits, str) else free_limits
    assert free_limits == {"logs": 200, "storage_bytes": 25 * 1024 * 1024, "rest_requests_day": 2000,
                           "mcp_calls_month": 1500, "ai_credits_month": 0}  # one limits vocabulary

    command.downgrade(cfg, BASELINE)
    with engine.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM users")).scalar_one() == len(USERS)
    command.upgrade(cfg, "head")
    engine.dispose()


def test_byo_schema_adds_columns_missing_from_existing_database(tmp_path: Path):
    engine = create_engine(f"sqlite:///{tmp_path / 'byo.db'}")
    build_byo_domain_metadata().create_all(bind=engine)
    with engine.begin() as conn:  # a BYO database created before source attribution existed
        for table in ("meal_logs", "exercise_logs", "body_metric_logs", "habit_logs"):
            conn.execute(text(f"ALTER TABLE {table} DROP COLUMN source_app_id"))
            conn.execute(text(f"ALTER TABLE {table} DROP COLUMN source_org_id"))

    ensure_byo_schema(engine)

    meal_logs = build_byo_domain_metadata().tables["meal_logs"]
    with engine.connect() as conn:
        assert conn.execute(select(meal_logs)).all() == []
    for table in ("meal_logs", "exercise_logs", "body_metric_logs", "habit_logs"):
        cols = {c["name"] for c in inspect(engine).get_columns(table)}
        assert {"source_app_id", "source_org_id"} <= cols, table
    engine.dispose()
