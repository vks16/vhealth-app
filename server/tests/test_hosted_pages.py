"""Hosted account pages on the API host render (they 500'd on Starlette 1.x)."""
from __future__ import annotations

import pytest

PAGES = [
    "/account/login",
    "/account/signup",
    "/account/forgot-password",
    "/account/verify-email",
    "/account/verify-email?token=not-a-real-token",
    "/account/reset-password?token=not-a-real-token",
]


@pytest.mark.parametrize("path", PAGES)
def test_hosted_page_renders(client, path):
    resp = client.get(path)
    assert resp.status_code == 200, resp.text[:300]
    assert resp.headers["content-type"].startswith("text/html")
    assert "<form" in resp.text or "verif" in resp.text.lower()


def test_signup_form_shows_check_email(client):
    resp = client.post("/account/signup", data={
        "email": "hosted@example.com", "full_name": "Hosted", "password": "StrongPass123!",
    })
    assert resp.status_code == 200
    assert "Check your inbox" in resp.text


def test_login_form_bad_password_shows_error(client):
    client.post("/account/signup", data={
        "email": "hosted-login@example.com", "full_name": "Hosted", "password": "StrongPass123!",
    })
    resp = client.post("/account/login", data={"email": "hosted-login@example.com", "password": "wrong-password"})
    assert resp.status_code == 200
    assert "<form" in resp.text


def test_login_form_success_sets_session_cookie(client):
    client.post("/account/signup", data={
        "email": "hosted-ok@example.com", "full_name": "Hosted", "password": "StrongPass123!",
    })
    resp = client.post(
        "/account/login",
        data={"email": "hosted-ok@example.com", "password": "StrongPass123!"},
        follow_redirects=False,
    )
    assert resp.status_code == 303
    assert "vh_session" in resp.headers.get("set-cookie", "")


def test_hosted_reset_page_resets_password(client):
    from tests.conftest import token_from_email

    client.post("/account/signup", data={"email": "hosted-reset@example.com", "full_name": "H", "password": "StrongPass123!"})
    client.post("/account/forgot-password", data={"email": "hosted-reset@example.com"})
    token = token_from_email("hosted-reset@example.com", "password_reset")
    page = client.get(f"/account/reset-password?token={token}")
    assert page.status_code == 200 and token in page.text
    done = client.post("/account/reset-password", data={"token": token, "new_password": "BrandNew123!"})
    assert done.status_code == 200
    assert "password has been changed" in done.text
    assert "console.example.com" in done.text  # console link
    login = client.post("/api/v1/account/login", json={"email": "hosted-reset@example.com", "password": "BrandNew123!"})
    assert login.status_code == 200


def test_account_page_disables_the_account(client, monkeypatch):
    import re

    from app.core.config import get_settings

    monkeypatch.setenv("SESSION_COOKIE_SECURE", "false")  # plain-http test client
    get_settings.cache_clear()
    client.post("/account/signup", data={"email": "hosted-off@example.com", "full_name": "H", "password": "StrongPass123!"})
    client.post("/account/login", data={"email": "hosted-off@example.com", "password": "StrongPass123!"},
                follow_redirects=False)
    page = client.get("/account")
    assert "Disable account" in page.text
    csrf = re.search(r'name="csrf" value="([^"]+)"', page.text).group(1)
    wrong = client.post("/account/disable", data={"csrf": csrf, "password": "nope"})
    assert "still on" in wrong.text
    done = client.post("/account/disable", data={"csrf": csrf, "password": "StrongPass123!"})
    assert "Your account is disabled" in done.text and "support@example.com" in done.text
    assert client.get("/account", follow_redirects=False).status_code == 303  # signed out
    again = client.post("/account/login", data={"email": "hosted-off@example.com", "password": "StrongPass123!"})
    assert "You disabled this account" in again.text
    get_settings.cache_clear()
