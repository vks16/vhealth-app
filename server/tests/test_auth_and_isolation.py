from __future__ import annotations

from app.core.config import get_settings
from app.models.platform import PersonalAccessToken, User
from tests.conftest import auth_headers, register_user


def test_health_and_openapi(client):
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json() == {"status": "ok"}

    docs = client.get("/docs")
    assert docs.status_code == 200

    schema = client.get("/openapi.json")
    assert schema.status_code == 200
    paths = schema.json()["paths"]
    assert "/api/v1/meals" in paths
    assert "/api/v1/meals/nutrients" in paths
    assert "/api/v1/exercises" in paths
    assert "/api/v1/dashboard" in paths
    assert "/mcp" in paths


def test_auth_lifecycle_argon2_refresh_rotation_and_pat(client, db_session):
    reg = register_user(client, "alice@example.com", "Password123!")
    access = reg["access_token"]
    refresh = reg["refresh_token"]

    user_row = db_session.query(User).filter(User.email == "alice@example.com").first()
    assert user_row is not None
    assert user_row.password_hash.startswith("$argon2")
    assert "Password123!" not in user_row.password_hash

    # Login
    login = client.post(
        "/api/v1/auth/login",
        json={"email": "ALICE@example.com", "password": "Password123!"},
    )
    assert login.status_code == 200

    # Refresh rotation invalidates old refresh token
    ref = client.post("/api/v1/auth/refresh", json={"refresh_token": refresh})
    assert ref.status_code == 200
    new_refresh = ref.json()["refresh_token"]
    assert new_refresh != refresh

    replay = client.post("/api/v1/auth/refresh", json={"refresh_token": refresh})
    assert replay.status_code == 401
    assert replay.json()["error"]["code"] == "unauthorized"

    # Update profile & auth/me
    me = client.patch(
        "/api/v1/auth/me",
        headers=auth_headers(access),
        json={"timezone": "Asia/Kolkata", "unit_system": "imperial"},
    )
    assert me.status_code == 200
    assert me.json()["timezone"] == "Asia/Kolkata"
    assert me.json()["unit_system"] == "imperial"

    # Personal Access Token is stored hashed and plaintext shown once
    pat_res = client.post(
        "/api/v1/auth/tokens",
        headers=auth_headers(access),
        json={"name": "ReadOnly Script", "scopes": ["dashboard:read"], "expires_in_days": 30},
    )
    assert pat_res.status_code == 201
    pat_body = pat_res.json()
    raw_pat = pat_body["token"]
    assert raw_pat.startswith("vhl_")

    pat_db = db_session.query(PersonalAccessToken).filter(PersonalAccessToken.id == pat_body["id"]).first()
    assert pat_db is not None
    assert pat_db.token_hash != raw_pat

    # Scope enforcement: dashboard:read succeeds, meals:write fails
    assert client.get("/api/v1/dashboard", headers=auth_headers(raw_pat)).status_code == 200
    deny = client.post(
        "/api/v1/meals/nutrients",
        headers=auth_headers(raw_pat),
        json={"calories_kcal": 100},
    )
    assert deny.status_code == 403
    assert deny.json()["error"]["code"] == "insufficient_scope"

    # Revoke PAT
    assert client.delete(f"/api/v1/auth/tokens/{pat_body['id']}", headers=auth_headers(access)).status_code == 204
    assert client.get("/api/v1/dashboard", headers=auth_headers(raw_pat)).status_code == 401

    # Logout & account deletion
    assert client.post("/api/v1/auth/logout", headers=auth_headers(access), json={"refresh_token": new_refresh}).status_code == 204
    assert client.post("/api/v1/auth/refresh", json={"refresh_token": new_refresh}).status_code == 401


def test_cross_user_isolation_and_export_delete(client):
    alice = register_user(client, "alice@example.com", "AlicePass123!")
    bob = register_user(client, "bob@example.com", "BobPass123!")
    h_alice = auth_headers(alice["access_token"])
    h_bob = auth_headers(bob["access_token"])

    meal = client.post(
        "/api/v1/meals",
        headers=h_alice,
        json={"meal_category": "lunch", "items": [{"cleaned_food_name": "dal", "calories_kcal": 250}]},
    ).json()["meal"]
    meal_id = meal["id"]
    item_id = meal["items"][0]["id"]

    ex = client.post(
        "/api/v1/exercises",
        headers=h_alice,
        json={"activity_type": "cardio", "activity_name": "running", "calories_burned_kcal": 300},
    ).json()
    ex_id = ex["id"]

    # Bob receives 404 on every owned resource belonging to Alice
    assert client.get(f"/api/v1/meals/{meal_id}", headers=h_bob).status_code == 404
    assert client.patch(f"/api/v1/meals/{meal_id}", headers=h_bob, json={"meal_category": "dinner"}).status_code == 404
    assert client.patch(f"/api/v1/meals/{meal_id}/items/{item_id}", headers=h_bob, json={"calories_kcal": 10}).status_code == 404
    assert client.delete(f"/api/v1/meals/{meal_id}", headers=h_bob).status_code == 404
    assert client.get(f"/api/v1/exercises/{ex_id}", headers=h_bob).status_code == 404
    assert client.delete(f"/api/v1/exercises/{ex_id}", headers=h_bob).status_code == 404

    # Export JSON & CSV for Alice
    exp_json = client.get("/api/v1/account/export?format=json", headers=h_alice)
    assert exp_json.status_code == 200
    assert len(exp_json.json()["meals"]) == 1
    assert len(exp_json.json()["exercises"]) == 1

    exp_csv = client.get("/api/v1/account/export?format=csv", headers=h_alice)
    assert exp_csv.status_code == 200
    assert "dal" in exp_csv.text or "running" in exp_csv.text

    # DELETE /account disables Alice's account (wrong password rejected); she's signed out
    assert client.request("DELETE", "/api/v1/account", headers=h_alice, json={"password": "wrong"}).status_code == 401
    assert client.request("DELETE", "/api/v1/account", headers=h_alice, json={"password": "AlicePass123!"}).status_code == 204
    assert client.get("/api/v1/auth/me", headers=h_alice).status_code == 401


def test_login_rate_limit(client, monkeypatch):
    monkeypatch.setenv("RL_LOGIN_LIMIT", "3")
    get_settings.cache_clear()
    register_user(client, "rl@example.com", "Password123!")

    for _ in range(3):
        r = client.post("/api/v1/auth/login", json={"email": "rl@example.com", "password": "wrong"})
        assert r.status_code == 401

    blocked = client.post("/api/v1/auth/login", json={"email": "rl@example.com", "password": "wrong"})
    assert blocked.status_code == 429
    assert blocked.json()["error"]["code"] == "rate_limited"
    assert "Retry-After" in blocked.headers
