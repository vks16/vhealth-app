"""/api/v1/auth/refresh and /logout must work for hosted-login sessions.

Sessions from POST /api/v1/account/login live in user_sessions (token families),
not the legacy refresh_tokens table. The admin console keeps that refresh token
in browser storage and renews through /api/v1/auth/refresh.
"""
from __future__ import annotations

PASSWORD = "StrongPass123!"


def _account_login(client, email: str) -> dict:
    client.post("/api/v1/account/signup", json={"email": email, "password": PASSWORD, "full_name": "S"})
    resp = client.post("/api/v1/account/login", json={"email": email, "password": PASSWORD})
    assert resp.status_code == 200, resp.text
    return resp.json()


def _refresh(client, token: str):
    return client.post("/api/v1/auth/refresh", json={"refresh_token": token})


def test_refresh_rotates_account_login_session(client):
    login = _account_login(client, "rotate@example.com")

    resp = _refresh(client, login["refresh_token"])
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["refresh_token"] != login["refresh_token"]
    assert data["user"]["email"] == "rotate@example.com"
    me = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {data['access_token']}"})
    assert me.status_code == 200

    # The rotated token works again; the spent one does not.
    assert _refresh(client, data["refresh_token"]).status_code == 200


def test_reusing_a_rotated_token_revokes_the_family(client):
    login = _account_login(client, "reuse@example.com")
    rotated = _refresh(client, login["refresh_token"]).json()

    assert _refresh(client, login["refresh_token"]).status_code == 401  # reuse
    assert _refresh(client, rotated["refresh_token"]).status_code == 401  # family revoked


def test_logout_revokes_account_login_session(client):
    login = _account_login(client, "logout@example.com")
    live = _refresh(client, login["refresh_token"])
    assert live.status_code == 200  # the session is valid before logout
    token = live.json()["refresh_token"]
    headers = {"Authorization": f"Bearer {live.json()['access_token']}"}

    resp = client.post("/api/v1/auth/logout", json={"refresh_token": token}, headers=headers)
    assert resp.status_code == 204
    assert _refresh(client, token).status_code == 401


def test_logout_all_revokes_account_login_sessions(client):
    first = _account_login(client, "logoutall@example.com")
    second = client.post(
        "/api/v1/account/login", json={"email": "logoutall@example.com", "password": PASSWORD}
    ).json()
    headers = {"Authorization": f"Bearer {first['access_token']}"}

    second_live = _refresh(client, second["refresh_token"])
    assert second_live.status_code == 200  # valid before logout-all

    resp = client.post("/api/v1/auth/logout-all", json={"include_pats": False}, headers=headers)
    assert resp.status_code == 204
    assert _refresh(client, first["refresh_token"]).status_code == 401
    assert _refresh(client, second_live.json()["refresh_token"]).status_code == 401


def test_legacy_auth_login_tokens_still_refresh(client):
    client.post("/api/v1/auth/register", json={
        "email": "legacy@example.com", "password": PASSWORD, "full_name": "L",
    })
    login = client.post("/api/v1/auth/login", json={"email": "legacy@example.com", "password": PASSWORD}).json()

    resp = _refresh(client, login["refresh_token"])
    assert resp.status_code == 200
    assert resp.json()["refresh_token"] != login["refresh_token"]


def test_unknown_refresh_token_is_rejected(client):
    assert _refresh(client, "x" * 40).status_code == 401
