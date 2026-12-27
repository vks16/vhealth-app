from __future__ import annotations

import pytest


def _signup_and_login(client, email="org@example.com"):
    resp = client.post("/api/v1/account/signup", json={
        "email": email,
        "password": "StrongPass123!",
        "full_name": "Org User",
    })
    token = resp.json()["access_token"] if "access_token" in resp.json() else None
    # Login to get token
    resp = client.post("/api/v1/account/login", json={
        "email": email,
        "password": "StrongPass123!",
    })
    return resp.json()["access_token"], resp.json()["user"]["id"]


def test_create_org(client):
    token, uid = _signup_and_login(client)
    headers = {"Authorization": f"Bearer {token}"}
    resp = client.post("/api/v1/developer/organizations", json={
        "name": "Test Org",
        "billing_country": "IN",
    }, headers=headers)
    assert resp.status_code == 200
    data = resp.json()
    assert data["name"] == "Test Org"
    assert data["billing_country"] == "IN"


def test_list_orgs(client):
    token, uid = _signup_and_login(client, "list@example.com")
    headers = {"Authorization": f"Bearer {token}"}
    client.post("/api/v1/developer/organizations", json={"name": "Org 1"}, headers=headers)
    resp = client.get("/api/v1/developer/organizations", headers=headers)
    assert resp.status_code == 200
    assert len(resp.json()) >= 1


def test_create_app(client):
    token, uid = _signup_and_login(client, "app@example.com")
    headers = {"Authorization": f"Bearer {token}"}
    resp = client.post("/api/v1/developer/organizations", json={"name": "App Org"}, headers=headers)
    org_id = resp.json()["id"]
    resp = client.post(f"/api/v1/developer/organizations/{org_id}/apps", json={
        "name": "Test App",
        "redirect_uris": ["http://localhost:3000/callback"],
        "scopes": ["profile:read", "nutrition:read"],
        "is_public": True,
    }, headers=headers)
    assert resp.status_code == 200
    data = resp.json()
    assert data["name"] == "Test App"
    assert "client_secret" in data
    assert data["client_id"].startswith("vhc_")


def test_org_tenant_isolation(client):
    token1, _ = _signup_and_login(client, "user1@example.com")
    token2, _ = _signup_and_login(client, "user2@example.com")
    headers1 = {"Authorization": f"Bearer {token1}"}
    headers2 = {"Authorization": f"Bearer {token2}"}

    resp = client.post("/api/v1/developer/organizations", json={"name": "User1 Org"}, headers=headers1)
    org_id = resp.json()["id"]

    # User2 should not access User1's org
    resp = client.get(f"/api/v1/developer/organizations/{org_id}", headers=headers2)
    assert resp.status_code == 403

def test_invite_accept_and_members_list_names(client):
    """Invite -> accept round trip; members list carries email and name for the console."""
    owner_token, _ = _signup_and_login(client, "owner-inv@example.com")
    oh = {"Authorization": f"Bearer {owner_token}"}
    org_id = client.post("/api/v1/developer/organizations", json={"name": "Inv Org"}, headers=oh).json()["id"]

    # The console only offers the roles the API accepts.
    assert client.post(f"/api/v1/developer/organizations/{org_id}/invites",
                       json={"email": "x@example.com", "role": "member"}, headers=oh).status_code == 422
    invite = client.post(f"/api/v1/developer/organizations/{org_id}/invites",
                         json={"email": "dev-inv@example.com", "role": "developer"}, headers=oh)
    assert invite.status_code == 200
    token = invite.json()["token"]

    dev_token, dev_id = _signup_and_login(client, "dev-inv@example.com")
    dh = {"Authorization": f"Bearer {dev_token}"}
    accepted = client.post("/api/v1/developer/organizations/invites/accept", json={"token": token}, headers=dh)
    assert accepted.status_code == 200, accepted.text
    assert accepted.json() == {"org_id": org_id, "user_id": dev_id, "role": "developer"}
    # A used token cannot be replayed.
    assert client.post("/api/v1/developer/organizations/invites/accept", json={"token": token}, headers=dh).status_code == 404

    members = client.get(f"/api/v1/developer/organizations/{org_id}/members", headers=oh).json()
    by_email = {m["email"]: m for m in members}
    assert by_email["owner-inv@example.com"]["role"] == "owner"
    assert by_email["dev-inv@example.com"]["role"] == "developer"
    assert by_email["dev-inv@example.com"]["full_name"] == "Org User"


def test_member_management_and_pending_invites(client):
    owner_token, _ = _signup_and_login(client, "mm-owner@example.com")
    oh = {"Authorization": f"Bearer {owner_token}"}
    org_id = client.post("/api/v1/developer/organizations", json={"name": "MM Org"}, headers=oh).json()["id"]
    base = f"/api/v1/developer/organizations/{org_id}"

    # Pending invites are listed; re-inviting the same address replaces the old link.
    first = client.post(f"{base}/invites", json={"email": "mm-dev@example.com", "role": "viewer"}, headers=oh).json()
    second = client.post(f"{base}/invites", json={"email": "MM-dev@example.com", "role": "developer"}, headers=oh).json()
    pending = client.get(f"{base}/invites", headers=oh).json()
    assert [(i["email"], i["role"]) for i in pending] == [("mm-dev@example.com", "developer")]

    dev_token, dev_id = _signup_and_login(client, "mm-dev@example.com")
    dh = {"Authorization": f"Bearer {dev_token}"}
    assert client.post("/api/v1/developer/organizations/invites/accept", json={"token": first["token"]}, headers=dh).status_code == 404
    assert client.post("/api/v1/developer/organizations/invites/accept", json={"token": second["token"]}, headers=dh).status_code == 200
    assert client.get(f"{base}/invites", headers=oh).json() == []

    # Inviting someone who is already a member is refused.
    assert client.post(f"{base}/invites", json={"email": "mm-dev@example.com"}, headers=oh).status_code == 409

    # Role change (never to owner), and the developer cannot manage the team.
    assert client.patch(f"{base}/members/{dev_id}", json={"role": "admin"}, headers=oh).json()["role"] == "admin"
    assert client.patch(f"{base}/members/{dev_id}", json={"role": "owner"}, headers=oh).status_code == 422
    assert client.patch(f"{base}/members/{dev_id}", json={"role": "viewer"}, headers=oh).status_code == 200
    assert client.get(f"{base}/invites", headers=dh).status_code == 403

    # Cancel a pending invite: its link stops working.
    third = client.post(f"{base}/invites", json={"email": "mm-x@example.com"}, headers=oh).json()
    assert client.delete(f"{base}/invites/{third['id']}", headers=oh).status_code == 204
    x_token, _ = _signup_and_login(client, "mm-x@example.com")
    assert client.post("/api/v1/developer/organizations/invites/accept", json={"token": third["token"]},
                       headers={"Authorization": f"Bearer {x_token}"}).status_code == 404

    # Removed members disappear from the list and can be invited back (same row reused).
    assert client.delete(f"{base}/members/{dev_id}", headers=oh).status_code in (200, 204)
    assert "mm-dev@example.com" not in [m["email"] for m in client.get(f"{base}/members", headers=oh).json()]
    again = client.post(f"{base}/invites", json={"email": "mm-dev@example.com", "role": "developer"}, headers=oh).json()
    rejoin = client.post("/api/v1/developer/organizations/invites/accept", json={"token": again["token"]}, headers=dh)
    assert rejoin.status_code == 200, rejoin.text
    assert "mm-dev@example.com" in [m["email"] for m in client.get(f"{base}/members", headers=oh).json()]
