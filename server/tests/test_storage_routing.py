from __future__ import annotations

import socket

from app.models.domain import MealLog
from app.models.platform import UserStorageSettings
from tests.conftest import auth_headers, register_user


def test_local_sqlite_mode_is_gone(client):
    """A SQLite file on the platform's own disk was uncapped storage with no benefit."""
    user = register_user(client, "byo@example.com", "StrongPass123!")
    resp = client.put("/api/v1/settings/storage", headers=auth_headers(user["access_token"]),
                      json={"storage_mode": "local_sqlite", "local_sqlite_path": "user_byo.db"})
    assert resp.status_code == 422


def test_remote_sql_routing_keeps_data_out_of_the_platform(client, db_session, tmp_path):
    """Writes for a remote_sql account land in that database, not the platform's (tables created on first use)."""
    from sqlalchemy import create_engine, text
    from app.core.security import encrypt_secret

    user = register_user(client, "remote-route@example.com", "StrongPass123!")
    h = auth_headers(user["access_token"])
    customer_db = tmp_path / "customer.db"
    # Point at a file the public-host check would refuse; this exercises the routing, not the URL validation.
    row = db_session.query(UserStorageSettings).filter(UserStorageSettings.user_id == user["user"]["id"]).first()
    row.storage_mode = "remote_sql"
    row.remote_database_url_encrypted = encrypt_secret(f"sqlite:///{customer_db}")
    db_session.commit()

    m = client.post("/api/v1/meals/nutrients", headers=h, json={"calories_kcal": 410, "label": "BYO smoothie"})
    assert m.status_code == 201, m.text
    assert db_session.query(MealLog).filter(MealLog.user_id == user["user"]["id"]).count() == 0
    with create_engine(f"sqlite:///{customer_db}").connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM meal_logs")).scalar() == 1

    usage = client.get("/api/v1/usage", headers=h).json()
    assert usage["storage_mode"] == "remote_sql" and usage["meters"]["logs_count"] == 0
    listed = client.get("/api/v1/meals", headers=h).json()
    assert listed["total"] == 1 and listed["items"][0]["raw_input_text"] == "BYO smoothie"


def test_people_cannot_switch_to_their_own_database(client):
    """Own databases are set up by an admin for Scale/Enterprise organizations."""
    user = register_user(client, "remote@example.com", "StrongPass123!")
    h = auth_headers(user["access_token"])
    refused = client.put("/api/v1/settings/storage", headers=h, json={
        "storage_mode": "remote_sql", "remote_database_url": "postgresql+psycopg://u:p@db.public.example:5432/db"})
    assert refused.status_code == 403 and refused.json()["error"]["code"] == "own_database_by_admin"
    back = client.put("/api/v1/settings/storage", headers=h, json={"storage_mode": "platform"})
    assert back.status_code == 200 and back.json()["storage_mode"] == "platform"
