"""Platform suspension takes effect immediately (both were no-ops for existing access)."""
from __future__ import annotations

import re

from tests.test_oauth_flow import (  # noqa: F401  (oauth_env is a fixture)
    REDIRECT, _authorize_url, _code_from, _consent, _dev_app, _exchange, _hosted_login, oauth_env,
)

PASSWORD = "StrongPass123!"


def _login(client, email):
    client.post("/api/v1/account/signup", json={"email": email, "password": PASSWORD, "full_name": "S"})
    return client.post("/api/v1/account/login", json={"email": email, "password": PASSWORD}).json()


def _uid(client, admin_h, email):
    users = client.get("/api/v1/platform/users?limit=200", headers=admin_h).json()["items"]
    return next(u["id"] for u in users if u["email"] == email)


def test_suspended_user_loses_existing_access(client, admin_token):
    admin_h = {"Authorization": f"Bearer {admin_token}"}
    login = _login(client, "suspend-me@example.com")
    h = {"Authorization": f"Bearer {login['access_token']}"}
    pat = client.post("/api/v1/auth/tokens", headers=h, json={"name": "agent", "scopes": ["dashboard:read"]}).json()["token"]
    uid = _uid(client, admin_h, "suspend-me@example.com")

    assert client.post(f"/api/v1/platform/users/{uid}/suspend", headers=admin_h).status_code == 200
    assert client.get("/api/v1/auth/me", headers=h).status_code == 401
    assert client.get("/api/v1/dashboard", headers={"Authorization": f"Bearer {pat}"}).status_code == 401
    assert client.post("/api/v1/auth/refresh", json={"refresh_token": login["refresh_token"]}).status_code == 401
    relogin = client.post("/api/v1/account/login", json={"email": "suspend-me@example.com", "password": PASSWORD})
    assert relogin.status_code in (401, 403)

    assert client.post(f"/api/v1/platform/users/{uid}/reactivate", headers=admin_h).status_code == 200
    assert client.get("/api/v1/auth/me", headers=h).status_code == 200
    assert client.get("/api/v1/dashboard", headers={"Authorization": f"Bearer {pat}"}).status_code == 200


def test_suspended_org_is_blocked_except_support_and_billing(oauth_env, admin_token):
    client = oauth_env
    admin_h = {"Authorization": f"Bearer {admin_token}"}
    app, org_id, dev_h = _dev_app(client, ["profile:read"])
    base = f"/api/v1/developer/organizations/{org_id}"

    # An end user connects the app before the suspension.
    url = _authorize_url(app["client_id"], scope="profile:read")
    _hosted_login(client, "suspended-org-user@example.com", url)
    code = _code_from(_consent(client, url)[1])["code"][0]
    app_token = _exchange(client, app, code).json()["access_token"]
    app_h = {"Authorization": f"Bearer {app_token}"}
    assert client.get("/api/v1/auth/me", headers=app_h).status_code == 200

    assert client.post(f"/api/v1/platform/organizations/{org_id}/suspend", headers=admin_h).status_code == 200
    blocked = client.get(f"{base}/apps", headers=dev_h)
    assert blocked.status_code == 403 and blocked.json()["error"]["code"] == "org_suspended"
    assert client.post(f"{base}/apps", headers=dev_h, json={
        "name": "x", "redirect_uris": [REDIRECT], "scopes": ["profile:read"]}).status_code == 403
    assert client.get(f"{base}/support/tickets", headers=dev_h).status_code == 200
    assert client.get(f"{base}/billing/subscription", headers=dev_h).status_code == 200
    # The org's app stops working everywhere.
    assert client.get("/api/v1/auth/me", headers=app_h).status_code == 401
    assert client.post("/api/v1/oauth/token", data={"grant_type": "client_credentials", "client_id": app["client_id"],
                       "client_secret": app["client_secret"]}).status_code in (400, 401)
    page = client.get(_authorize_url(app["client_id"], scope="profile:read"), follow_redirects=False)
    assert page.status_code == 400 and re.search("unavailable", page.text)

    assert client.post(f"/api/v1/platform/organizations/{org_id}/reactivate", headers=admin_h).status_code == 200
    assert client.get(f"{base}/apps", headers=dev_h).status_code == 200
    assert client.get("/api/v1/auth/me", headers=app_h).status_code == 200
