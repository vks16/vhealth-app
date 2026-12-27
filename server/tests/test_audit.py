"""Developer and account actions land in the platform audit log."""
from __future__ import annotations

import json

PASSWORD = "StrongPass123!"


def _login(client, email):
    client.post("/api/v1/account/signup", json={"email": email, "password": PASSWORD, "full_name": "A"})
    token = client.post("/api/v1/account/login", json={"email": email, "password": PASSWORD}).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def test_developer_actions_are_audited(client, admin_token):
    owner = _login(client, "audit-owner@example.com")
    org_id = client.post("/api/v1/developer/organizations", json={"name": "Audit Org"}, headers=owner).json()["id"]
    base = f"/api/v1/developer/organizations/{org_id}"
    app = client.post(f"{base}/apps", headers=owner, json={
        "name": "Audited", "redirect_uris": ["https://a.example/cb"], "scopes": ["profile:read"],
    }).json()
    client.post(f"{base}/apps/{app['id']}/rotate-secret", headers=owner)
    invite = client.post(f"{base}/invites", headers=owner, json={"email": "audit-dev@example.com", "role": "developer"}).json()
    dev = _login(client, "audit-dev@example.com")
    dev_id = client.post("/api/v1/developer/organizations/invites/accept", headers=dev, json={"token": invite["token"]}).json()["user_id"]
    client.patch(f"{base}/members/{dev_id}", headers=owner, json={"role": "admin"})
    client.delete(f"{base}/members/{dev_id}", headers=owner)
    pat = client.post("/api/v1/auth/tokens", headers=owner, json={"name": "agent", "scopes": ["mcp"]}).json()
    client.delete(f"/api/v1/auth/tokens/{pat['id']}", headers=owner)
    client.get("/api/v1/account/export", headers=owner)

    logs = client.get("/api/v1/platform/system/audit?limit=200", headers={"Authorization": f"Bearer {admin_token}"}).json()
    actions = [entry["action"] for entry in logs["items"]]
    for expected in ("org_created", "app_created", "app_secret_rotated", "member_invited", "invite_accepted",
                     "member_role_changed", "member_removed", "pat_created", "pat_revoked", "account_exported"):
        assert expected in actions, (expected, actions)
    org_entries = client.get(f"/api/v1/platform/system/audit?org_id={org_id}&limit=200",
                             headers={"Authorization": f"Bearer {admin_token}"}).json()["items"]
    assert all(e["org_id"] == org_id for e in org_entries) and len(org_entries) >= 6


def test_audit_payloads_carry_no_emails_or_secrets(client, admin_token, db_session):
    from app.models.system import AuditLog

    owner = _login(client, "audit-pii@example.com")
    org_id = client.post("/api/v1/developer/organizations", json={"name": "PII Org"}, headers=owner).json()["id"]
    client.post(f"/api/v1/developer/organizations/{org_id}/invites", headers=owner,
                json={"email": "secret-person@example.com", "role": "viewer"})
    app = client.post(f"/api/v1/developer/organizations/{org_id}/apps", headers=owner, json={
        "name": "X", "redirect_uris": ["https://x.example/cb"], "scopes": ["profile:read"]}).json()
    rows = db_session.query(AuditLog).filter(AuditLog.org_id == org_id).all()
    blob = json.dumps([[r.before_json, r.after_json] for r in rows])
    assert "secret-person@example.com" not in blob and "@" not in blob
    assert app["client_secret"] not in blob
