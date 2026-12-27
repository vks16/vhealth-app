"""Requests and responses for sign-in, tokens, the current user and personal access tokens (/auth, /account)."""
from __future__ import annotations

from datetime import datetime
from typing import Literal
from zoneinfo import ZoneInfo

from pydantic import BaseModel, EmailStr, Field, field_validator


def validate_iana_timezone(value: str) -> str:
    """Return the timezone if it's a valid IANA name (e.g. Asia/Kolkata); raise ValueError otherwise."""
    try:
        ZoneInfo(value)
    except Exception as exc:
        raise ValueError(f"Unknown IANA timezone: {value}") from exc
    return value


class RegisterRequest(BaseModel):
    """Create an account (legacy /auth/register): email, password, name, timezone, units, optional captcha."""
    email: EmailStr
    password: str = Field(min_length=8, max_length=256)
    full_name: str = Field(min_length=1, max_length=200)
    timezone: str = Field(default="UTC", max_length=64)
    unit_system: Literal["metric", "imperial"] = "metric"
    captcha_token: str | None = None

    @field_validator("timezone")
    @classmethod
    def _check_tz(cls, v: str) -> str:
        """Reject unknown timezone names."""
        return validate_iana_timezone(v)


class LoginRequest(BaseModel):
    """Sign in with email and password, plus an MFA code when enabled (captcha when enabled)."""
    email: EmailStr
    password: str = Field(min_length=1, max_length=256)
    captcha_token: str | None = None
    mfa_code: str | None = None


class RefreshRequest(BaseModel):
    """Exchange a refresh token for a new access token (the refresh token rotates)."""
    refresh_token: str = Field(min_length=16, max_length=512)


class LogoutRequest(BaseModel):
    """Sign out one session by its refresh token."""
    refresh_token: str = Field(min_length=16, max_length=512)


class LogoutAllRequest(BaseModel):
    """Sign out every session, optionally revoking personal access tokens too."""
    include_pats: bool = False


class ChangePasswordRequest(BaseModel):
    """Change password (needs the current one)."""
    current_password: str = Field(min_length=1, max_length=256)
    new_password: str = Field(min_length=8, max_length=256)


class AccountDeleteRequest(BaseModel):
    """Disable the account, confirmed with the password (optional for Google-only accounts, which have none)."""
    password: str | None = Field(default=None, max_length=256)


class UserMePatch(BaseModel):
    """Edit your name, timezone or units."""
    full_name: str | None = Field(default=None, min_length=1, max_length=200)
    timezone: str | None = Field(default=None, max_length=64)
    unit_system: Literal["metric", "imperial"] | None = None

    @field_validator("timezone")
    @classmethod
    def _check_tz(cls, v: str | None) -> str | None:
        """Reject unknown timezone names."""
        if v is None:
            return None
        return validate_iana_timezone(v)


class UserOut(BaseModel):
    """The signed-in user as the API returns them."""
    id: int
    email: EmailStr
    full_name: str
    timezone: str
    unit_system: str
    plan_tier: str
    storage_mode: str
    is_admin: bool
    email_verified: bool = False
    brand_display_name: str | None = None
    brand_logo_url: str | None = None
    brand_primary_color: str | None = None


class AuthTokenResponse(BaseModel):
    """Tokens issued at sign-in or refresh, with the user."""
    user: UserOut
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    expires_in: int


class PatCreateRequest(BaseModel):
    """Create a personal access token with a name, scopes and optional expiry."""
    name: str = Field(min_length=1, max_length=120)
    scopes: list[str] = Field(default_factory=lambda: ["mcp", "meals:write", "exercises:write", "dashboard:read"])
    expires_in_days: int | None = Field(default=90, ge=1, le=3650)


class PatOut(BaseModel):
    """A personal access token's details (never the token itself)."""
    id: int
    name: str
    token_prefix: str
    scopes: list[str]
    last_used_at: datetime | None = None
    expires_at: datetime | None = None
    revoked_at: datetime | None = None
    created_at: datetime


class PatCreateResponse(PatOut):
    """A new personal access token, including the full token shown only this once."""
    token: str
