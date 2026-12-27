from __future__ import annotations

import os
from pathlib import Path
import sys

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text

SERVER_ROOT = Path(__file__).resolve().parents[1]
if str(SERVER_ROOT) not in sys.path:
    sys.path.insert(0, str(SERVER_ROOT))

os.environ.setdefault("JWT_SECRET", "test-secret-key-at-least-32-bytes-long-123456")  # required setting

from app.core.config import get_settings
from app.core.rate_limit import rate_limiter
from app.db.session import dispose_all_engines, get_platform_session_factory
from app.main import create_app
from app.services import maintenance_service, settings_service
from app.services.ops_service import telemetry

# Opt-in Postgres run (CI sets it). Every test wipes this database's public schema.
TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL", "")


def reset_test_database(url: str) -> None:
    engine = create_engine(url)
    with engine.begin() as conn:
        conn.execute(text("DROP SCHEMA public CASCADE"))
        conn.execute(text("CREATE SCHEMA public"))
    engine.dispose()


@pytest.fixture()
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_file = tmp_path / "platform.db"

    if TEST_DATABASE_URL:
        reset_test_database(TEST_DATABASE_URL)
    monkeypatch.setenv("DATABASE_URL", TEST_DATABASE_URL or f"sqlite:///{db_file}")
    monkeypatch.setenv("JWT_SECRET", "test-secret-key-at-least-32-bytes-long-123456")
    monkeypatch.setenv("CAPTCHA_ENABLED", "false")
    monkeypatch.setenv("REDIS_URL", "")
    monkeypatch.setenv("GITHUB_DISPATCH_TOKEN", "")  # never call GitHub from tests
    monkeypatch.setenv("RATE_LIMIT_ENABLED", "true")
    # Most tests exercise flows after verification; tests/test_email_verification.py turns it on.
    monkeypatch.setenv("EMAIL_VERIFICATION_REQUIRED", "false")
    monkeypatch.setenv("OPS_SCHEDULER_ENABLED", "false")
    monkeypatch.setenv("OPS_STATE_PATH", str(tmp_path / "ops_state.json"))
    monkeypatch.setenv("BACKUP_DIR", str(tmp_path / "backups"))

    get_settings.cache_clear()
    dispose_all_engines()
    rate_limiter.reset()
    telemetry.reset()
    maintenance_service.invalidate_cache()
    settings_service.invalidate_cache()

    alembic_cfg = Config(str(SERVER_ROOT / "alembic.ini"))
    alembic_cfg.set_main_option("script_location", str(SERVER_ROOT / "alembic"))
    command.upgrade(alembic_cfg, "head")

    app = create_app()
    with TestClient(app) as tc:
        yield tc

    dispose_all_engines()
    get_settings.cache_clear()
    rate_limiter.reset()
    telemetry.reset()
    maintenance_service.invalidate_cache()
    settings_service.invalidate_cache()


@pytest.fixture()
def db_session(client):
    factory = get_platform_session_factory()
    db = factory()
    try:
        yield db
    finally:
        db.close()


def register_user(
    client: TestClient,
    email: str = "alice@example.com",
    password: str = "StrongPass123!",
    full_name: str = "Alice Tester",
    timezone: str = "UTC",
) -> dict:
    resp = client.post(
        "/api/v1/auth/register",
        json={
            "email": email,
            "password": password,
            "full_name": full_name,
            "timezone": timezone,
            "unit_system": "metric",
        },
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


BUYER_IN = {"name": "Acme Labs Private Limited", "line1": "4 MG Road", "city": "Pune", "postal_code": "411001",
            "state_code": "27"}
BUYER_ABROAD = {"name": "Acme Inc.", "line1": "1 Market Street", "city": "San Francisco", "postal_code": "94105",
                "region": "California", "country_name": "United States"}


def fill_billing_details(client, org_id: int, headers: dict[str, str], country: str = "IN", **overrides) -> dict:
    """Give an organization the invoice name and address that paying requires."""
    body = {**(BUYER_IN if country == "IN" else BUYER_ABROAD), **overrides}
    resp = client.put(f"/api/v1/developer/organizations/{org_id}/billing/details", headers=headers, json=body)
    assert resp.status_code == 200, resp.text
    return resp.json()


def auth_headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def make_admin(db_session, user_id: int) -> None:
    """Grant platform_owner role and set is_admin=True for a test user."""
    from app.models.platform import User
    from app.models.identity import UserRole
    user = db_session.query(User).filter(User.id == user_id).first()
    if user:
        user.is_admin = True
    existing = db_session.query(UserRole).filter(
        UserRole.user_id == user_id, UserRole.role == "platform_owner"
    ).first()
    if not existing:
        db_session.add(UserRole(user_id=user_id, role="platform_owner"))
    db_session.commit()


@pytest.fixture()
def admin_token(client, db_session) -> str:
    """Sign up a user and grant platform_owner. Returns a Bearer token."""
    client.post("/api/v1/account/signup", json={
        "email": "admin@test.com",
        "password": "StrongPass123!",
        "full_name": "Admin User",
    })
    resp = client.post("/api/v1/account/login", json={
        "email": "admin@test.com",
        "password": "StrongPass123!",
    })
    token = resp.json()["access_token"]
    from app.models.platform import User
    user = db_session.query(User).filter(User.email == "admin@test.com").first()
    make_admin(db_session, user.id)
    return token


def queued_email(to: str, template: str):
    """Latest email queued for `to` with `template` (the worker would send it)."""
    from app.models.system import EmailLog

    db = get_platform_session_factory()()
    try:
        row = (
            db.query(EmailLog)
            .filter(EmailLog.to_email == to, EmailLog.template == template)
            .order_by(EmailLog.id.desc())
            .first()
        )
        assert row is not None, f"no {template} email queued for {to}"
        db.expunge(row)
        return row
    finally:
        db.close()


def token_from_email(to: str, template: str) -> str:
    """The ?token= value from the link in the latest matching email."""
    import re
    from urllib.parse import unquote

    match = re.search(r"[?&]token=([^\s&\"<]+)", queued_email(to, template).body_text or "")
    assert match, f"no token link in the {template} email to {to}"
    return unquote(match.group(1))
