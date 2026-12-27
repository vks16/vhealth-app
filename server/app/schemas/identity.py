"""Requests and responses for the hosted account (/account): signup, email verification, passwords, MFA, sessions, connected apps."""
from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, EmailStr, Field


class SignupRequest(BaseModel):
    """Create an account, accepting the current terms and privacy versions."""
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)
    full_name: str = Field(min_length=1, max_length=200)
    timezone: str = "UTC"
    unit_system: Literal["metric", "imperial"] = "metric"
    captcha_token: str | None = None
    terms_version: str | None = None
    privacy_version: str | None = None


class LoginRequest(BaseModel):
    """Sign in with email and password, plus an MFA code when enabled."""
    email: EmailStr
    password: str
    captcha_token: str | None = None
    mfa_code: str | None = None


class VerifyEmailRequest(BaseModel):
    """Confirm an email address with the token from the verification link."""
    token: str


class ForgotPasswordRequest(BaseModel):
    """Ask for a password reset email."""
    email: EmailStr
    captcha_token: str | None = None


class ResetPasswordRequest(BaseModel):
    """Set a new password with the token from the reset email."""
    token: str
    new_password: str = Field(min_length=8, max_length=128)


class ChangeEmailRequest(BaseModel):
    """Change the account email (needs the password; the new address must be verified)."""
    new_email: EmailStr
    password: str


class MfaEnrollResponse(BaseModel):
    """A new authenticator secret, its QR URI and one-time recovery codes."""
    secret: str
    qr_uri: str
    recovery_codes: list[str]


class MfaVerifyRequest(BaseModel):
    """A 6-digit code from the authenticator app."""
    code: str


class SessionOut(BaseModel):
    """One signed-in session (device, IP, last used)."""
    id: int
    user_agent: str | None
    ip: str | None
    created_at: datetime
    last_used_at: datetime | None
    expires_at: datetime


class ConnectedAppOut(BaseModel):
    """An app the user authorized, with its scopes."""
    app_id: int
    client_id: str
    app_name: str
    scopes: list[str]
    granted_at: datetime
    last_used_at: datetime | None


class IdentityUserOut(BaseModel):
    """The account as the hosted account pages see it."""
    id: int
    email: str
    full_name: str
    email_verified_at: datetime | None
    mfa_enabled: bool
    status: str
    created_at: datetime