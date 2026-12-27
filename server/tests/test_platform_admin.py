from __future__ import annotations

from tests.conftest import make_admin


def _signup_and_login(client, email="regular@example.com"):
    client.post("/api/v1/account/signup", json={
        "email": email,
        "password": "StrongPass123!",
        "full_name": "Regular User",
    })
    resp = client.post("/api/v1/account/login", json={
        "email": email,
        "password": "StrongPass123!",
    })
    return resp.json()["access_token"]


def test_platform_routes_reject_non_admin(client):
    """Non-admin user gets 403 on all platform admin routes."""
    token = _signup_and_login(client)
    headers = {"Authorization": f"Bearer {token}"}
    for path in [
        "/api/v1/platform/organizations",
        "/api/v1/platform/users",
        "/api/v1/platform/billing/subscriptions",
        "/api/v1/platform/system/health",
        "/api/v1/platform/system/audit",
    ]:
        resp = client.get(path, headers=headers)
        assert resp.status_code == 403, f"{path} should reject non-admin"


def test_platform_orgs_list(client, admin_token):
    headers = {"Authorization": f"Bearer {admin_token}"}
    resp = client.get("/api/v1/platform/organizations", headers=headers)
    assert resp.status_code == 200
    data = resp.json()
    assert "items" in data
    assert "total" in data


def test_platform_users_list(client, admin_token):
    headers = {"Authorization": f"Bearer {admin_token}"}
    resp = client.get("/api/v1/platform/users", headers=headers)
    assert resp.status_code == 200
    data = resp.json()
    assert "items" in data
    assert len(data["items"]) >= 1


def test_platform_system_health(client, admin_token):
    headers = {"Authorization": f"Bearer {admin_token}"}
    resp = client.get("/api/v1/platform/system/health", headers=headers)
    assert resp.status_code == 200
    assert resp.json()["database"] == "ok"


def test_platform_system_audit(client, admin_token):
    headers = {"Authorization": f"Bearer {admin_token}"}
    resp = client.get("/api/v1/platform/system/audit", headers=headers)
    assert resp.status_code == 200
    assert "items" in resp.json()


def test_platform_billing_subscriptions_empty(client, admin_token):
    headers = {"Authorization": f"Bearer {admin_token}"}
    resp = client.get("/api/v1/platform/billing/subscriptions", headers=headers)
    assert resp.status_code == 200
    assert resp.json()["total"] == 0


def test_rbac_picks_highest_role(client, db_session):
    """User with both platform_readonly and platform_admin should pass admin checks."""
    token = _signup_and_login(client, "multirole@example.com")
    headers = {"Authorization": f"Bearer {token}"}

    from app.models.platform import User
    from app.models.identity import UserRole
    user = db_session.query(User).filter(User.email == "multirole@example.com").first()
    # Give two roles: readonly (lower) and admin (higher)
    db_session.add(UserRole(user_id=user.id, role="platform_readonly"))
    db_session.add(UserRole(user_id=user.id, role="platform_admin"))
    db_session.commit()

    # Should pass platform_admin check (the higher role)
    resp = client.post("/api/v1/platform/plans", json={
        "code": "rbac_test",
        "name": "RBAC Test",
        "audience": "developer",
    }, headers=headers)
    assert resp.status_code == 200


def test_extend_trial_negative_days_rejected(client, admin_token):
    headers = {"Authorization": f"Bearer {admin_token}"}
    resp = client.post("/api/v1/platform/billing/subscriptions/1/extend-trial", json={
        "days": -5,
    }, headers=headers)
    assert resp.status_code == 422


def test_extend_trial_zero_days_rejected(client, admin_token):
    headers = {"Authorization": f"Bearer {admin_token}"}
    resp = client.post("/api/v1/platform/billing/subscriptions/1/extend-trial", json={
        "days": 0,
    }, headers=headers)
    assert resp.status_code == 422
