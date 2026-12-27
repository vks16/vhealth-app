"""Verification, invite and account emails, with EMAIL_VERIFICATION_REQUIRED on."""
from __future__ import annotations

import pytest

from app.core.config import get_settings
from tests.conftest import queued_email, token_from_email

PASSWORD = "StrongPass123!"


@pytest.fixture
def verification_on(client, monkeypatch):
    monkeypatch.setenv("EMAIL_VERIFICATION_REQUIRED", "true")
    get_settings.cache_clear()
    yield client
    get_settings.cache_clear()


def _signup_login(client, email: str, name: str = "Ver User") -> dict:
    client.post("/api/v1/account/signup", json={"email": email, "password": PASSWORD, "full_name": name})
    resp = client.post("/api/v1/account/login", json={"email": email, "password": PASSWORD})
    assert resp.status_code == 200
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def _verify(client, email: str) -> None:
    resp = client.post("/api/v1/account/verify-email", json={"token": token_from_email(email, "verify_email")})
    assert resp.status_code == 200, resp.text


def test_unverified_user_cannot_create_org_until_verified(verification_on):
    client = verification_on
    headers = _signup_login(client, "gate@example.com")
    assert client.get("/api/v1/auth/me", headers=headers).json()["email_verified"] is False

    resp = client.post("/api/v1/developer/organizations", json={"name": "Gate Org"}, headers=headers)
    assert resp.status_code == 403
    assert resp.json()["error"]["code"] == "email_not_verified"

    _verify(client, "gate@example.com")
    assert client.get("/api/v1/auth/me", headers=headers).json()["email_verified"] is True
    assert client.post("/api/v1/developer/organizations", json={"name": "Gate Org"}, headers=headers).status_code == 200


def test_verification_link_points_at_hosted_page_and_works_once(verification_on):
    client = verification_on
    _signup_login(client, "link@example.com")
    email = queued_email("link@example.com", "verify_email")
    assert email.subject == "Verify your Vhealth email"
    assert "/account/verify-email?token=" in email.body_text and email.body_html
    token = token_from_email("link@example.com", "verify_email")
    page = client.get(f"/account/verify-email?token={token}")
    assert page.status_code == 200 and "has been verified" in page.text
    assert client.post("/api/v1/account/verify-email", json={"token": token}).status_code == 400


def test_resend_verification(verification_on):
    client = verification_on
    headers = _signup_login(client, "resend@example.com")
    first = queued_email("resend@example.com", "verify_email").id

    resp = client.post("/api/v1/account/resend-verification", headers=headers)
    assert resp.status_code == 202
    assert queued_email("resend@example.com", "verify_email").id != first

    _verify(client, "resend@example.com")
    resp = client.post("/api/v1/account/resend-verification", headers=headers)
    assert resp.status_code == 409
    assert resp.json()["error"]["code"] == "already_verified"


def test_legacy_register_and_hosted_signup_send_verification(verification_on):
    client = verification_on
    client.post("/api/v1/auth/register", json={"email": "legacy-v@example.com", "password": PASSWORD, "full_name": "L"})
    assert queued_email("legacy-v@example.com", "verify_email")
    client.post("/account/signup", data={"email": "hosted-v@example.com", "full_name": "H", "password": PASSWORD})
    assert queued_email("hosted-v@example.com", "verify_email")


def test_invite_email_and_matching_verified_account_required(verification_on):
    client = verification_on
    owner = _signup_login(client, "inv-owner@example.com", "Owner Name")
    _verify(client, "inv-owner@example.com")
    org_id = client.post("/api/v1/developer/organizations", json={"name": "Mail Org"}, headers=owner).json()["id"]

    resp = client.post(f"/api/v1/developer/organizations/{org_id}/invites",
                       json={"email": "Invitee@Example.com", "role": "developer"}, headers=owner)
    assert resp.status_code == 200
    email = queued_email("invitee@example.com", "org_invite")
    assert email.subject == "You're invited to Mail Org on Vhealth"
    assert "Owner Name invited you" in email.body_text and "/invite?token=" in email.body_text
    token = token_from_email("invitee@example.com", "org_invite")
    assert token == resp.json()["token"]

    # Someone else holding the link cannot use it.
    other = _signup_login(client, "someone-else@example.com")
    _verify(client, "someone-else@example.com")
    resp = client.post("/api/v1/developer/organizations/invites/accept", json={"token": token}, headers=other)
    assert resp.status_code == 403
    assert resp.json()["error"]["code"] == "invite_email_mismatch"

    # The invited address must be verified first.
    invitee = _signup_login(client, "invitee@example.com")
    resp = client.post("/api/v1/developer/organizations/invites/accept", json={"token": token}, headers=invitee)
    assert resp.status_code == 403
    assert resp.json()["error"]["code"] == "email_not_verified"

    _verify(client, "invitee@example.com")
    resp = client.post("/api/v1/developer/organizations/invites/accept", json={"token": token}, headers=invitee)
    assert resp.status_code == 200
    assert resp.json()["role"] == "developer"


def test_forgot_password_for_unknown_email_queues_nothing(client):
    from app.db.session import get_platform_session_factory
    from app.models.system import EmailLog

    resp = client.post("/api/v1/account/forgot-password", json={"email": "nobody@example.com"})
    assert resp.status_code == 200
    db = get_platform_session_factory()()
    try:
        assert db.query(EmailLog).filter(EmailLog.to_email == "nobody@example.com").count() == 0
    finally:
        db.close()
