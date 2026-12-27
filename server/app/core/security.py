"""Passwords, tokens, encryption of stored secrets, URL safety checks and Turnstile captcha."""
from __future__ import annotations

import hashlib
import ipaddress
import secrets
import socket
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx
import jwt
from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError, VerificationError
from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy.engine import make_url

from app.core.config import get_settings
from app.core.errors import VhealthError

_ph = PasswordHasher()

ALLOWED_REMOTE_SCHEMES = {
    "postgresql",
    "postgresql+psycopg",
    "postgresql+psycopg2",
    "mysql",
    "mysql+pymysql",
    "mariadb",
    "mariadb+pymysql",
}


def utcnow() -> datetime:
    """Current time in UTC (timezone-aware)."""
    return datetime.now(timezone.utc)


def ensure_utc(dt: datetime | None) -> datetime:
    """Treat a naive datetime as UTC (SQLite returns naive values); None becomes the epoch."""
    if dt is None:
        return utcnow()
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def hash_password(password: str) -> str:
    """Hash a password with Argon2."""
    return _ph.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    """Check a password against its Argon2 hash (False on mismatch or a malformed hash)."""
    try:
        return _ph.verify(password_hash, password)
    except (VerifyMismatchError, VerificationError):
        return False


def sha256_hex(value: str) -> str:
    """SHA-256 of a string as hex; used to store tokens without keeping them."""
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def generate_refresh_token() -> str:
    """A new random refresh token (stored only as its hash)."""
    return secrets.token_urlsafe(48)


def generate_pat_token() -> tuple[str, str, str]:
    """A new personal access token: returns (full token shown once, prefix for display, hash to store)."""
    raw = f"vhl_{secrets.token_urlsafe(32)}"
    return raw, raw[:12], sha256_hex(raw)


def create_access_token(user_id: int) -> tuple[str, int]:
    """Sign a short-lived JWT access token for a user; returns (token, expires in seconds)."""
    settings = get_settings()
    now = utcnow()
    ttl = settings.jwt_access_token_expire_seconds
    payload = {
        "sub": str(user_id),
        "type": "access",
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(seconds=ttl)).timestamp()),
    }
    token = jwt.encode(payload, settings.jwt_secret, algorithm=settings.jwt_algorithm)
    return token, ttl


def decode_access_token(token: str) -> dict[str, Any]:
    """Verify and decode an access token. Raises VhealthError(401) if invalid or expired."""
    settings = get_settings()
    try:
        # OAuth app tokens carry aud=issuer; first-party tokens have no aud. PyJWT rejects any
        # aud unless told which to expect, so check it here instead.
        payload = jwt.decode(
            token, settings.jwt_secret, algorithms=[settings.jwt_algorithm], options={"verify_aud": False}
        )
    except jwt.PyJWTError as exc:
        raise VhealthError(401, "unauthorized", "Invalid or expired access token") from exc
    if "aud" in payload and payload["aud"] != settings.oauth_issuer:
        raise VhealthError(401, "unauthorized", "Access token was issued for a different audience")
    if payload.get("type") != "access" or not payload.get("sub"):
        raise VhealthError(401, "unauthorized", "Invalid access token claims")
    return payload


def encrypt_secret(value: str) -> str:
    """Encrypt a value that must be readable again (customer database URL, two-step sign-in key) for storage (Fernet)."""
    fernet = Fernet(get_settings().effective_fernet_key)
    return fernet.encrypt(value.encode("utf-8")).decode("utf-8")


def decrypt_secret(ciphertext: str) -> str:
    """Decrypt a value stored with :func:`encrypt_secret`."""
    fernet = Fernet(get_settings().effective_fernet_key)
    try:
        return fernet.decrypt(ciphertext.encode("utf-8")).decode("utf-8")
    except InvalidToken as exc:
        raise VhealthError(500, "storage_config_error", "A stored secret can't be decrypted: the encryption key has changed") from exc


def validate_remote_sql_url(raw_url: str) -> str:
    """Check a customer-supplied database URL is safe to connect to.

    Only Postgres/MySQL drivers, no localhost or private/link-local addresses (SSRF protection).
    Returns the normalised URL; raises VhealthError(422) otherwise.
    """
    cleaned = raw_url.strip()
    if not cleaned:
        raise VhealthError(422, "invalid_remote_url", "remote_database_url is required")
    try:
        parsed = make_url(cleaned)
    except Exception as exc:
        raise VhealthError(422, "invalid_remote_url", "Invalid remote database URL syntax") from exc

    if parsed.drivername not in ALLOWED_REMOTE_SCHEMES:
        raise VhealthError(
            422,
            "unsupported_dialect",
            f"Unsupported remote SQL dialect '{parsed.drivername}'",
        )

    host = parsed.host
    if not host:
        raise VhealthError(422, "invalid_remote_url", "remote_database_url must include a host")

    port = parsed.port or 5432
    try:
        addr_info = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise VhealthError(422, "ssrf_blocked", f"Could not resolve remote host '{host}'") from exc

    if not addr_info:
        raise VhealthError(422, "ssrf_blocked", f"Remote host '{host}' resolved to no addresses")

    for entry in addr_info:
        ip_str = entry[4][0]
        ip = ipaddress.ip_address(ip_str)
        if (
            ip.is_private
            or ip.is_loopback
            or ip.is_link_local
            or ip.is_reserved
            or ip.is_multicast
            or ip.is_unspecified
        ):
            raise VhealthError(
                403,
                "ssrf_blocked",
                "Remote database host resolves to a restricted/private IP range",
            )

    return cleaned


async def verify_turnstile(captcha_token: str | None, remote_ip: str | None = None) -> None:
    """Verify a Cloudflare Turnstile token when CAPTCHA_ENABLED; raises VhealthError(400) if it fails."""
    settings = get_settings()
    if not settings.captcha_enabled:
        return
    if not captcha_token:
        raise VhealthError(403, "captcha_failed", "CAPTCHA verification token is required")
    if not settings.turnstile_secret_key:
        raise VhealthError(500, "captcha_misconfigured", "CAPTCHA is enabled without TURNSTILE_SECRET_KEY")

    payload: dict[str, Any] = {
        "secret": settings.turnstile_secret_key,
        "response": captcha_token,
    }
    if remote_ip:
        payload["remoteip"] = remote_ip

    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            resp = await client.post("https://challenges.cloudflare.com/turnstile/v0/siteverify", data=payload)
            data = resp.json()
    except Exception as exc:
        raise VhealthError(403, "captcha_failed", "CAPTCHA verification failed") from exc

    if not data.get("success"):
        raise VhealthError(403, "captcha_failed", "CAPTCHA challenge rejected")
