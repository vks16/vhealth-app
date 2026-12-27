from __future__ import annotations

import pytest

from app.services import identity_service
from app.models.platform import User
from tests.conftest import queued_email, token_from_email


def test_signup_creates_user(client):
    resp = client.post("/api/v1/account/signup", json={
        "email": "test@example.com",
        "password": "StrongPass123!",
        "full_name": "Test User",
    })
    assert resp.status_code == 201
    data = resp.json()
    assert data["email"] == "test@example.com"
    assert data["email_verified"] is False
    # The token only travels in the email, never in the API response.
    assert "verification_token" not in data
    email = queued_email("test@example.com", "verify_email")
    assert "/account/verify-email?token=" in email.body_text


def test_signup_duplicate_email(client):
    client.post("/api/v1/account/signup", json={
        "email": "dup@example.com",
        "password": "StrongPass123!",
        "full_name": "Dup User",
    })
    resp = client.post("/api/v1/account/signup", json={
        "email": "dup@example.com",
        "password": "StrongPass123!",
        "full_name": "Dup User 2",
    })
    assert resp.status_code == 409


def test_verify_email(client):
    resp = client.post("/api/v1/account/signup", json={
        "email": "verify@example.com",
        "password": "StrongPass123!",
        "full_name": "Verify User",
    })
    token = token_from_email("verify@example.com", "verify_email")
    resp = client.post("/api/v1/account/verify-email", json={"token": token})
    assert resp.status_code == 200
    assert resp.json()["verified"] is True


def test_login_unverified_blocked(client):
    resp = client.post("/api/v1/account/signup", json={
        "email": "unverified@example.com",
        "password": "StrongPass123!",
        "full_name": "Unverified User",
    })
    # Login should work but email_verified is false
    resp = client.post("/api/v1/account/login", json={
        "email": "unverified@example.com",
        "password": "StrongPass123!",
    })
    assert resp.status_code == 200
    assert resp.json()["user"]["email_verified"] is False


def test_login_invalid_credentials(client):
    client.post("/api/v1/account/signup", json={
        "email": "login@example.com",
        "password": "StrongPass123!",
        "full_name": "Login User",
    })
    resp = client.post("/api/v1/account/login", json={
        "email": "login@example.com",
        "password": "WrongPassword!",
    })
    assert resp.status_code == 401


def test_forgot_password(client):
    client.post("/api/v1/account/signup", json={
        "email": "forgot@example.com",
        "password": "StrongPass123!",
        "full_name": "Forgot User",
    })
    resp = client.post("/api/v1/account/forgot-password", json={
        "email": "forgot@example.com",
    })
    assert resp.status_code == 200
    assert "reset link" in resp.json()["detail"].lower() or "sent" in resp.json()["detail"].lower()


def test_password_reset(client):
    resp = client.post("/api/v1/account/signup", json={
        "email": "reset@example.com",
        "password": "StrongPass123!",
        "full_name": "Reset User",
    })
    client.post("/api/v1/account/forgot-password", json={"email": "reset@example.com"})
    assert client.post("/api/v1/account/reset-password", json={
        "token": "invalid-token",
        "new_password": "NewPass123!",
    }).status_code == 400

    token = token_from_email("reset@example.com", "password_reset")
    assert "/account/reset-password?token=" in queued_email("reset@example.com", "password_reset").body_text
    resp = client.post("/api/v1/account/reset-password", json={"token": token, "new_password": "NewPass123!"})
    assert resp.status_code == 200, resp.text
    old = client.post("/api/v1/account/login", json={"email": "reset@example.com", "password": "StrongPass123!"})
    new = client.post("/api/v1/account/login", json={"email": "reset@example.com", "password": "NewPass123!"})
    assert old.status_code == 401
    assert new.status_code == 200
    # A reset link works once.
    assert client.post("/api/v1/account/reset-password", json={"token": token, "new_password": "Other123!x"}).status_code == 400


def test_two_step_key_is_encrypted_and_sign_in_needs_a_code(client, db_session):
    import json

    import pyotp

    from app.core.security import decrypt_secret
    from app.models.identity import MfaCredential

    creds = {"email": "twostep@example.com", "password": "StrongPass123!"}
    assert client.post("/api/v1/account/signup", json={**creds, "full_name": "Two Step"}).status_code == 201

    def sign_in(**extra):
        return client.post("/api/v1/account/login", json={**creds, **extra})

    h = {"Authorization": f"Bearer {sign_in().json()['access_token']}"}
    enrolled = client.post("/api/v1/account/mfa/enroll", headers=h).json()

    # Neither the key nor a backup code can be read from the saved row.
    saved = db_session.query(MfaCredential).one()
    assert enrolled["secret"] not in saved.secret_encrypted
    assert decrypt_secret(saved.secret_encrypted) == enrolled["secret"]
    hashes = json.dumps(saved.recovery_codes_hash_json)
    assert len(enrolled["recovery_codes"]) == 10 and not any(c in hashes for c in enrolled["recovery_codes"])

    code = pyotp.TOTP(enrolled["secret"]).now
    assert client.post("/api/v1/account/mfa/confirm", headers=h, json={"code": code()}).status_code == 200
    assert sign_in().json()["error"]["code"] == "mfa_required"
    assert sign_in(mfa_code="not-it").json()["error"]["code"] == "invalid_mfa"
    assert sign_in(mfa_code=code()).status_code == 200
