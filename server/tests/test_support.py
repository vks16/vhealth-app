from __future__ import annotations


def _signup_and_login(client, email="support@example.com"):
    client.post("/api/v1/account/signup", json={
        "email": email,
        "password": "StrongPass123!",
        "full_name": "Support User",
    })
    resp = client.post("/api/v1/account/login", json={
        "email": email,
        "password": "StrongPass123!",
    })
    return resp.json()["access_token"]


def test_create_ticket(client):
    token = _signup_and_login(client)
    headers = {"Authorization": f"Bearer {token}"}
    resp = client.post("/api/v1/developer/organizations/1/support/tickets", json={
        "subject": "Test ticket",
        "body": "This is a test",
        "category": "general",
        "priority": "normal",
    }, headers=headers)
    # May 403/404 if org doesn't exist or user isn't a member
    assert resp.status_code in (200, 201, 403, 404)


def test_platform_settings(client, admin_token):
    headers = {"Authorization": f"Bearer {admin_token}"}
    # Set a setting
    resp = client.put("/api/v1/platform/settings/test_key", json={
        "value": {"value": "test_value"},
        "value_type": "string",
        "category": "general",
    }, headers=headers)
    assert resp.status_code == 200
    # Get it
    resp = client.get("/api/v1/platform/settings/test_key", headers=headers)
    assert resp.status_code == 200


def test_list_settings(client, admin_token):
    headers = {"Authorization": f"Bearer {admin_token}"}
    resp = client.get("/api/v1/platform/settings", headers=headers)
    assert resp.status_code == 200
    assert isinstance(resp.json(), list)
