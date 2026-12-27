"""Maintenance mode: only admins (is_admin) can flip it and use the API while it's on."""
from __future__ import annotations

from app.services import maintenance_service
from tests.conftest import auth_headers
from tests.test_billing_details import make_ready  # switching off needs complete billing details

PASSWORD = "StrongPass123!"
ADMIN_ORIGIN = "https://admin.example.com"


def _user(client, email="member@example.com"):
    client.post("/api/v1/account/signup", json={"email": email, "password": PASSWORD, "full_name": "Member"})
    tokens = client.post("/api/v1/account/login", json={"email": email, "password": PASSWORD}).json()
    return tokens, auth_headers(tokens["access_token"])


def _switch(client, admin_h, enabled, note=None):
    resp = client.put("/api/v1/platform/maintenance", headers=admin_h, json={"enabled": enabled, "note": note})
    assert resp.status_code == 200, resp.text
    return resp.json()


def test_status_and_who_can_flip(client, admin_token):
    admin_h = auth_headers(admin_token)
    _, user_h = _user(client)
    assert client.get("/api/v1/public/status").json() == {"maintenance": False, "note": None}

    # Only is_admin users, with a session.
    assert client.put("/api/v1/platform/maintenance", headers=user_h, json={"enabled": True}).status_code == 403
    assert client.get("/api/v1/platform/maintenance", headers=user_h).status_code == 403
    too_long = client.put("/api/v1/platform/maintenance", headers=admin_h, json={"enabled": True, "note": "x" * 201})
    assert too_long.status_code == 422

    on = _switch(client, admin_h, True, "  Back at 6 PM IST  ")
    assert on["enabled"] and on["note"] == "Back at 6 PM IST" and on["since"]
    assert on["updated_by"]["email"] == "admin@test.com"
    assert client.get("/api/v1/public/status").json() == {"maintenance": True, "note": "Back at 6 PM IST"}

    # Editing the note keeps the start time; an empty note clears it.
    edited = _switch(client, admin_h, True, "Back at 7 PM IST")
    assert edited["since"] == on["since"] and edited["note"] == "Back at 7 PM IST"
    assert _switch(client, admin_h, True, "   ")["note"] is None

    make_ready(client, admin_h)
    off = _switch(client, admin_h, False, "ignored")
    assert off == {"enabled": False, "note": None, "since": None, "updated_by": off["updated_by"], "billing_missing": []}
    assert client.get("/api/v1/public/status").json() == {"maintenance": False, "note": None}

    actions = [e["action"] for e in client.get("/api/v1/platform/system/audit?limit=10", headers=admin_h).json()["items"]]
    for action in ("maintenance_enabled", "maintenance_note_updated", "maintenance_disabled"):
        assert action in actions


def test_gate_blocks_everyone_but_admins(client, admin_token):
    admin_h = auth_headers(admin_token)
    tokens, user_h = _user(client)
    pat = client.post("/api/v1/auth/tokens", headers=user_h, json={"name": "mcp", "scopes": ["mcp", "meals:read"]}).json()["token"]
    pat_h = auth_headers(pat)
    _switch(client, admin_h, True, "Back at 6 PM IST")

    # Everyone else: 503 maintenance with the note, whatever the credential.
    blocked = client.get("/api/v1/meals", headers=user_h)
    assert blocked.status_code == 503
    assert blocked.json()["error"]["code"] == "maintenance"
    assert blocked.json()["error"]["details"]["note"] == "Back at 6 PM IST"
    assert blocked.headers["retry-after"] == "300"
    assert client.get("/api/v1/meals", headers=pat_h).status_code == 503
    mcp = client.post("/mcp", headers=pat_h, json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    assert mcp.status_code == 503
    assert client.get("/api/v1/developer/organizations", headers=user_h).status_code == 503
    assert client.get("/api/v1/platform/system/health", headers=user_h).status_code == 503
    signup = client.post("/api/v1/account/signup", json={"email": "new@example.com", "password": PASSWORD, "full_name": "N"})
    assert signup.status_code == 503
    page = client.get("/account/login")
    assert page.status_code == 503 and "Under maintenance" in page.text and "Back at 6 PM IST" in page.text

    # The console can read the 503 cross-origin (the gate runs inside CORS).
    cors = client.get("/api/v1/meals", headers=user_h | {"Origin": ADMIN_ORIGIN})
    assert cors.status_code == 503 and cors.headers["access-control-allow-origin"] == ADMIN_ORIGIN

    # Always open: sign-in, refresh, /auth/me (the console reads is_admin), status, health, webhooks.
    login = client.post("/api/v1/account/login", json={"email": "member@example.com", "password": PASSWORD})
    assert login.status_code == 200
    me = client.get("/api/v1/auth/me", headers=user_h)
    assert me.status_code == 200 and me.json()["is_admin"] is False
    assert client.post("/api/v1/auth/refresh", json={"refresh_token": tokens["refresh_token"]}).status_code == 200
    assert client.get("/health").status_code == 200
    assert client.get("/api/v1/public/pricing").status_code != 503
    for provider in ("razorpay", "anything"):  # reach the handler ("not configured" / 404), not the gate
        hook = client.post(f"/api/v1/billing/webhooks/{provider}", content=b"{}")
        assert "maintenance" not in hook.text, hook.text

    # Admins: everything works.
    assert client.get("/api/v1/meals", headers=admin_h).status_code == 200
    assert client.get("/api/v1/platform/system/health", headers=admin_h).status_code == 200

    make_ready(client, admin_h)
    _switch(client, admin_h, False)
    assert client.get("/api/v1/meals", headers=user_h).status_code == 200
    assert client.post("/mcp", headers=pat_h, json={"jsonrpc": "2.0", "id": 2, "method": "tools/list"}).status_code == 200
    assert client.get("/account/login").status_code == 200


def test_cli_switch_for_lockouts(client, db_session, admin_token):
    from app.cli import maintenance_command

    make_ready(client, auth_headers(admin_token))
    _, user_h = _user(client)
    assert maintenance_command(db_session, "on", "Back soon")[0].startswith("maintenance: on since")
    assert client.get("/api/v1/meals", headers=user_h).status_code == 503
    assert maintenance_command(db_session, "status")[1] == "note: Back soon"
    assert maintenance_command(db_session, "off") == ["maintenance: off"]
    assert client.get("/api/v1/meals", headers=user_h).status_code == 200


def test_state_parsing_tolerates_generic_settings_writes():
    assert maintenance_service._parse(True).enabled
    assert not maintenance_service._parse(False).enabled
    assert not maintenance_service._parse({"value": False, "note": "x"}).enabled
    state = maintenance_service._parse({"value": True, "note": "n" * 500, "since": 5, "updated_by": "x"})
    assert state.enabled and len(state.note) == 200 and state.since is None and state.updated_by is None
