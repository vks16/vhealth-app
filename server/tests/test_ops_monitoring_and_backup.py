from __future__ import annotations

from email import message_from_bytes
from pathlib import Path
import smtplib
import zipfile

from app.core.config import Settings, get_settings
from app.db.session import _create_engine_for_url
from app.models.platform import User
from app.services import ops_service
from tests.conftest import register_user


class _FakeSMTP:
    sent_messages: list = []

    def __init__(self, host: str, port: int, timeout: int = 20):
        self.host = host
        self.port = port
        self.timeout = timeout
        self.started_tls = False
        self.logged_in_user = None

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def starttls(self):
        self.started_tls = True

    def login(self, user: str, _password: str):
        self.logged_in_user = user

    def send_message(self, msg):
        _FakeSMTP.sent_messages.append(msg)


def test_pool_sizing_defaults_and_non_sqlite_config(client):
    settings = get_settings()
    assert settings.db_pool_size == 10
    assert settings.db_max_overflow == 15
    assert settings.db_pool_timeout == 10

    pg_platform = _create_engine_for_url("postgresql+psycopg://u:p@localhost:5432/vhealth", use_platform_pool=True)
    assert pg_platform.pool.size() == 10
    assert pg_platform.pool._max_overflow == 15
    pg_platform.dispose()

    pg_byo = _create_engine_for_url("postgresql+psycopg://u:p@localhost:5432/user_db", use_platform_pool=False)
    assert pg_byo.pool.size() == 1  # at most 3 connections per customer database per process
    assert pg_byo.pool._max_overflow == 2
    pg_byo.dispose()


def test_admin_system_stats_auth_and_telemetry(client, db_session, monkeypatch):
    monkeypatch.setenv("ADMIN_API_KEY", "ops-secret-key-123")
    get_settings.cache_clear()

    # Non-admin denied
    reg = register_user(client, email="viewer@example.com")
    r_denied = client.get("/api/v1/admin/system-stats", headers={"Authorization": f"Bearer {reg['access_token']}"})
    assert r_denied.status_code == 403

    r_bad_key = client.get("/api/v1/admin/system-stats", headers={"X-Admin-Api-Key": "wrong-key"})
    assert r_bad_key.status_code == 403

    # Valid X-Admin-Api-Key allowed
    r_key = client.get("/api/v1/admin/system-stats", headers={"X-Admin-Api-Key": "ops-secret-key-123"})
    assert r_key.status_code == 200, r_key.text
    body = r_key.json()
    assert body["overall_status"] in ("ok", "warn", "upgrade")
    assert body["traffic"]["total_requests"] >= 2
    assert body["database"]["users_count"] == 1
    assert isinstance(body["recommendations"], list) and len(body["recommendations"]) >= 1

    # Admin user Bearer token allowed
    user = db_session.query(User).filter(User.email == "viewer@example.com").first()
    assert user is not None
    user.is_admin = True
    db_session.commit()

    r_admin = client.get("/api/v1/admin/system-stats", headers={"Authorization": f"Bearer {reg['access_token']}"})
    assert r_admin.status_code == 200


def test_deterministic_upgrade_recommendations():
    settings = Settings()
    traffic = {"window_requests": 100, "p95_ms": 950.0, "error_5xx_rate_pct": 3.5}
    db_pool = {"max_connections": 25, "checked_out": 20}
    database = {"pg_max_connections": 60, "pg_total_connections": 50}
    host = {"ram_used_pct": 85.0, "swap_used_pct": 60.0, "disk_used_pct": 80.0, "load_per_cpu": 0.95}

    overall, recs = ops_service.evaluate_recommendations(traffic, db_pool, database, host, settings)
    codes = {r["code"] for r in recs}
    assert overall == "upgrade"
    assert {"memory_pressure", "disk_space_low", "db_pool_saturation", "pg_connections_high", "http_5xx_spike"} <= codes


def test_ops_run_alerts_monthly_report_and_encrypted_backup(client, tmp_path: Path, monkeypatch):
    _FakeSMTP.sent_messages = []
    monkeypatch.setattr(smtplib, "SMTP", _FakeSMTP)
    monkeypatch.setenv("ADMIN_API_KEY", "ops-secret-key-123")
    monkeypatch.setenv("REPORT_EMAIL", "hello@example.com")
    monkeypatch.setenv("SMTP_HOST", "smtp.example.com")
    monkeypatch.setenv("SMTP_PORT", "587")
    monkeypatch.setenv("SMTP_USER", "bot@example.com")
    monkeypatch.setenv("SMTP_PASSWORD", "app-pass")
    monkeypatch.setenv("BACKUP_ZIP_PASSWORD", "zip-secret-pass")
    monkeypatch.setenv("BACKUP_DIR", str(tmp_path / "backups"))
    monkeypatch.setenv("BACKUP_MAX_EMAIL_BYTES", "20971520")
    get_settings.cache_clear()

    register_user(client, email="seed@example.com")

    resp = client.post(
        "/api/v1/admin/ops/run",
        headers={"X-Admin-Api-Key": "ops-secret-key-123"},
        json={
            "send_alerts": True,
            "send_monthly_report": True,
            "run_backup": True,
            "force_alert": True,
        },
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["alert_email"]["sent"] is True
    assert data["monthly_report_email"]["sent"] is True
    assert data["backup"]["ok"] is True
    assert data["backup"]["encrypted"] is True
    assert data["backup"]["email"]["sent"] is True

    archive = Path(data["backup"]["archive_path"])
    assert archive.exists()
    assert zipfile.is_zipfile(archive)

    # Alert + Monthly Report + Backup Attachment = 3 emails captured
    assert len(_FakeSMTP.sent_messages) == 3
    parsed_bak = message_from_bytes(_FakeSMTP.sent_messages[2].as_bytes())
    attachments = [part.get_filename() for part in parsed_bak.walk() if part.get_filename()]
    assert archive.name in attachments

    # Oversized backup (> max email bytes) must NOT attach archive, sends warning notice instead
    _FakeSMTP.sent_messages = []
    monkeypatch.setenv("BACKUP_MAX_EMAIL_BYTES", "1")
    get_settings.cache_clear()

    resp_big = client.post(
        "/api/v1/admin/ops/run",
        headers={"X-Admin-Api-Key": "ops-secret-key-123"},
        json={"send_alerts": False, "send_monthly_report": False, "run_backup": True},
    )
    assert resp_big.status_code == 200
    assert resp_big.json()["backup"]["email"]["attached"] is None
    assert "Exceeded Email Size Cap" in _FakeSMTP.sent_messages[0]["Subject"]
