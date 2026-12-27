from __future__ import annotations

import pytest


def _signup_and_login(client, email="oauth@example.com"):
    client.post("/api/v1/account/signup", json={
        "email": email,
        "password": "StrongPass123!",
        "full_name": "OAuth User",
    })
    resp = client.post("/api/v1/account/login", json={
        "email": email,
        "password": "StrongPass123!",
    })
    return resp.json()["access_token"], resp.json()["user"]["id"]


def _create_org_and_app(client, token):
    headers = {"Authorization": f"Bearer {token}"}
    resp = client.post("/api/v1/developer/organizations", json={"name": "OAuth Org"}, headers=headers)
    org_id = resp.json()["id"]
    resp = client.post(f"/api/v1/developer/organizations/{org_id}/apps", json={
        "name": "OAuth App",
        "redirect_uris": ["http://localhost:3000/callback"],
        "scopes": ["profile:read", "nutrition:read"],
        "is_public": True,
    }, headers=headers)
    return org_id, resp.json()


def test_oauth_discovery(client):
    resp = client.get("/api/v1/oauth/.well-known/oauth-authorization-server")
    assert resp.status_code == 200
    data = resp.json()
    assert "authorization_endpoint" in data
    assert "token_endpoint" in data
    assert "S256" in data["code_challenge_methods_supported"]


def test_oauth_jwks(client):
    resp = client.get("/api/v1/oauth/.well-known/jwks.json")
    assert resp.status_code == 200
    assert "keys" in resp.json()


def test_client_credentials_grant(client):
    token, uid = _signup_and_login(client, "cc@example.com")
    org_id, app = _create_org_and_app(client, token)
    resp = client.post("/api/v1/oauth/token", data={
        "grant_type": "client_credentials",
        "client_id": app["client_id"],
        "client_secret": app["client_secret"],
        "scope": "profile:read",
    })
    assert resp.status_code == 200
    data = resp.json()
    assert "access_token" in data
    assert data["token_type"] == "Bearer"


def test_client_credentials_invalid_secret(client):
    token, uid = _signup_and_login(client, "cc2@example.com")
    org_id, app = _create_org_and_app(client, token)
    resp = client.post("/api/v1/oauth/token", data={
        "grant_type": "client_credentials",
        "client_id": app["client_id"],
        "client_secret": "wrong-secret",
        "scope": "profile:read",
    })
    assert resp.status_code == 400 or resp.status_code == 401


def test_oauth_token_invalid_grant(client):
    resp = client.post("/api/v1/oauth/token", data={
        "grant_type": "authorization_code",
        "client_id": "vhc_nonexistent",
        "code": "invalid-code",
        "redirect_uri": "http://localhost:3000/callback",
    })
    assert resp.status_code in (400, 401)


def test_oauth_userinfo_no_token(client):
    resp = client.get("/api/v1/oauth/userinfo")
    assert resp.status_code == 401

def test_discovery_endpoints_are_real_routes(client):
    """Every URL the discovery document advertises must resolve to a route."""
    from urllib.parse import urlparse

    doc = client.get("/api/v1/oauth/.well-known/oauth-authorization-server").json()
    for key in ("authorization_endpoint", "token_endpoint", "revocation_endpoint", "userinfo_endpoint", "jwks_uri"):
        path = urlparse(doc[key]).path
        resp = client.options(path) if key in ("token_endpoint", "revocation_endpoint") else client.get(path)
        assert resp.status_code != 404, f"{key} -> {path} is not a route"
