from __future__ import annotations


def _signup_and_login(client, email="dev@example.com"):
    client.post("/api/v1/account/signup", json={
        "email": email,
        "password": "StrongPass123!",
        "full_name": "Dev User",
    })
    resp = client.post("/api/v1/account/login", json={
        "email": email,
        "password": "StrongPass123!",
    })
    return resp.json()["access_token"]


def test_org_members_list(client):
    token = _signup_and_login(client)
    headers = {"Authorization": f"Bearer {token}"}
    resp = client.post("/api/v1/developer/organizations", json={"name": "Members Org"}, headers=headers)
    org_id = resp.json()["id"]
    resp = client.get(f"/api/v1/developer/organizations/{org_id}/members", headers=headers)
    assert resp.status_code == 200
    members = resp.json()
    assert len(members) == 1
    assert members[0]["role"] == "owner"


def test_org_usage(client):
    token = _signup_and_login(client, "usage@example.com")
    headers = {"Authorization": f"Bearer {token}"}
    resp = client.post("/api/v1/developer/organizations", json={"name": "Usage Org"}, headers=headers)
    org_id = resp.json()["id"]
    resp = client.get(f"/api/v1/developer/organizations/{org_id}/usage", headers=headers)
    assert resp.status_code == 200
    data = resp.json()
    assert "meters" in data
    assert data["meters"]["api_request"] == 0


def test_invite_rejects_owner_role(client):
    """Cannot invite someone as owner — Literal validation should reject it."""
    token = _signup_and_login(client, "inviter@example.com")
    headers = {"Authorization": f"Bearer {token}"}
    resp = client.post("/api/v1/developer/organizations", json={"name": "Invite Org"}, headers=headers)
    org_id = resp.json()["id"]
    resp = client.post(f"/api/v1/developer/organizations/{org_id}/invites", json={
        "email": "victim@example.com",
        "role": "owner",
    }, headers=headers)
    assert resp.status_code == 422


def test_update_role_rejects_owner(client):
    """Cannot set a member's role to owner — Literal validation should reject it."""
    token = _signup_and_login(client, "rolechange@example.com")
    headers = {"Authorization": f"Bearer {token}"}
    resp = client.post("/api/v1/developer/organizations", json={"name": "Role Org"}, headers=headers)
    org_id = resp.json()["id"]
    resp = client.patch(f"/api/v1/developer/organizations/{org_id}/members/999", json={
        "role": "owner",
    }, headers=headers)
    assert resp.status_code == 422


def test_update_role_rejects_garbage(client):
    """Cannot set an invalid role string."""
    token = _signup_and_login(client, "garbage@example.com")
    headers = {"Authorization": f"Bearer {token}"}
    resp = client.post("/api/v1/developer/organizations", json={"name": "Garbage Org"}, headers=headers)
    org_id = resp.json()["id"]
    resp = client.patch(f"/api/v1/developer/organizations/{org_id}/members/999", json={
        "role": "superadmin",
    }, headers=headers)
    assert resp.status_code == 422
