"""Hosted account identity: signup, email verification, sign-in with MFA, password reset, sessions, social logins and platform roles."""
from __future__ import annotations

import secrets
import uuid
from datetime import timedelta

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.errors import VhealthError
from app.core.security import (
    decrypt_secret,
    encrypt_secret,
    ensure_utc,
    hash_password,
    sha256_hex,
    utcnow,
    verify_password,
)
from app.models.identity import (
    EmailVerificationToken,
    MfaCredential,
    OAuthAccount,
    PasswordResetToken,
    UserConsent,
    UserRole,
    UserSession,
)
from app.models.platform import UsageMeter, User, UserStorageSettings
from app.models.domain import UserNutritionProfile
from app.schemas.identity import SignupRequest
from app.services import account_emails


def _issue_session(
    platform_db: Session,
    user: User,
    user_agent: str | None = None,
    ip: str | None = None,
    family_id: str | None = None,
) -> tuple[str, str]:
    """Issue a refresh token session + access token. Returns (access_token, raw_refresh).

    A new login starts a token family; rotation passes the existing family_id.
    """
    from app.core.security import create_access_token

    settings = get_settings()
    access_token, _ = create_access_token(user.id)
    raw_refresh = secrets.token_urlsafe(48)
    family_id = family_id or str(uuid.uuid4())
    session_row = UserSession(
        user_id=user.id,
        refresh_token_hash=sha256_hex(raw_refresh),
        token_family_id=family_id,
        user_agent=user_agent,
        ip=ip,
        expires_at=utcnow() + timedelta(days=settings.refresh_token_expire_days),
    )
    platform_db.add(session_row)
    platform_db.commit()
    return access_token, raw_refresh


def signup_user(platform_db: Session, payload: SignupRequest) -> User:
    """Create an account, record the accepted terms/privacy versions and email a verification link. Raises VhealthError(409) if the email is taken."""
    normalized_email = payload.email.strip().lower()
    existing = platform_db.query(User).filter(User.email == normalized_email).first()
    if existing is not None:
        raise VhealthError(409, "email_already_registered", "An account with this email already exists")

    user = User(
        email=normalized_email,
        password_hash=hash_password(payload.password),
        full_name=payload.full_name.strip(),
        timezone=payload.timezone,
        unit_system=payload.unit_system,
        plan_tier="free",
        email_verified_at=None,
        status="active",
        terms_version=payload.terms_version,
        privacy_version=payload.privacy_version,
    )
    platform_db.add(user)
    platform_db.flush()

    mk = utcnow().strftime("%Y-%m")
    platform_db.add(UserStorageSettings(user_id=user.id, storage_mode="platform"))
    platform_db.add(UsageMeter(user_id=user.id, mcp_calls_month_key=mk, llm_parses_month_key=mk))
    platform_db.add(UserNutritionProfile(user_id=user.id, allergies_json=[]))
    platform_db.flush()

    raw_token = _create_verification_token(platform_db, user)

    # Record consents
    if payload.terms_version:
        platform_db.add(UserConsent(
            user_id=user.id, document_type="tos", version=payload.terms_version, ip=None
        ))
    if payload.privacy_version:
        platform_db.add(UserConsent(
            user_id=user.id, document_type="privacy", version=payload.privacy_version, ip=None
        ))
    platform_db.commit()

    # The raw token only ever leaves the server inside the email.
    account_emails.queue_verification_email(platform_db, user.email, user.full_name, raw_token)
    return user


def _create_verification_token(platform_db: Session, user: User) -> str:
    """Make a one-time verification token (stored hashed) and return the raw token for the link."""
    raw_token = secrets.token_urlsafe(32)
    platform_db.add(EmailVerificationToken(
        user_id=user.id,
        token_hash=sha256_hex(raw_token),
        expires_at=utcnow() + timedelta(hours=24),
    ))
    platform_db.commit()
    return raw_token


def resend_verification_email(platform_db: Session, user: User) -> None:
    """Send a fresh verification link (earlier links stay valid until they expire)."""
    if user.email_verified_at is not None:
        raise VhealthError(409, "already_verified", "Email is already verified")
    raw_token = _create_verification_token(platform_db, user)
    account_emails.queue_verification_email(platform_db, user.email, user.full_name, raw_token)


def require_active(user: User) -> None:
    """Refuse a disabled or suspended account, saying how to get it back.

    Raises VhealthError(403, "account_disabled") when the person disabled it themselves, else
    (403, "account_suspended"). Call only after the password (or Google) proved who it is.
    """
    if user.is_active:
        return
    contact = get_settings().support_email
    if user.status == "disabled":
        raise VhealthError(403, "account_disabled",
                           f"You disabled this account. To use it again, email {contact} and we'll turn it back on.")
    raise VhealthError(403, "account_suspended", f"This account is suspended. Contact {contact}.")


def require_verified_email(user: User) -> None:
    """Gate actions that need a confirmed address."""
    if get_settings().email_verification_required and user.email_verified_at is None:
        raise VhealthError(403, "email_not_verified", "Verify your email address first")


def verify_email(platform_db: Session, token: str) -> User:
    """Mark the email verified using a link token. Raises VhealthError(400) if the token is unknown, used or expired."""
    token_hash = sha256_hex(token)
    row = platform_db.query(EmailVerificationToken).filter(
        EmailVerificationToken.token_hash == token_hash
    ).first()
    if row is None or row.consumed_at is not None:
        raise VhealthError(400, "invalid_token", "Invalid or already used verification token")
    if ensure_utc(row.expires_at) <= utcnow():
        raise VhealthError(400, "token_expired", "Verification token has expired")

    user = platform_db.query(User).filter(User.id == row.user_id).first()
    if user is None:
        raise VhealthError(404, "not_found", "User not found")

    user.email_verified_at = utcnow()
    row.consumed_at = utcnow()
    platform_db.commit()
    return user


def confirmed_mfa(platform_db: Session, user: User) -> MfaCredential | None:
    """The user's confirmed authenticator, or None when two-step sign-in is off."""
    return platform_db.query(MfaCredential).filter(
        MfaCredential.user_id == user.id, MfaCredential.confirmed_at.isnot(None)
    ).first()


def check_mfa(platform_db: Session, user: User, mfa_code: str | None) -> None:
    """Refuse a sign-in without the right authenticator code; does nothing when two-step sign-in is off.

    Every way of signing in calls this before it hands out a session.
    Raises VhealthError(401, "mfa_required") without a code and (401, "invalid_mfa") for a wrong one.
    """
    mfa = confirmed_mfa(platform_db, user)
    if mfa is None:
        return
    if not mfa_code:
        raise VhealthError(401, "mfa_required", "MFA code required")
    import pyotp

    if not pyotp.TOTP(decrypt_secret(mfa.secret_encrypted)).verify(mfa_code, valid_window=1):
        raise VhealthError(401, "invalid_mfa", "Invalid MFA code")


def login_user(
    platform_db: Session, email: str, password: str, mfa_code: str | None = None
) -> tuple[User, str, str]:
    """Check email, password and (when enabled) the MFA code; return (user, access token, refresh token).

    Raises VhealthError(401) for wrong credentials, (403) disabled or suspended account (see require_active),
    (401, "mfa_required") when a code is needed.
    """
    normalized_email = email.strip().lower()
    user = platform_db.query(User).filter(User.email == normalized_email).first()
    if user is None or not user.password_hash or not verify_password(password, user.password_hash):
        raise VhealthError(401, "invalid_credentials", "Invalid credentials")
    require_active(user)

    check_mfa(platform_db, user, mfa_code)

    user.last_login_at = utcnow()
    platform_db.commit()

    access_token, raw_refresh = _issue_session(platform_db, user)
    return user, access_token, raw_refresh


def forgot_password(platform_db: Session, email: str) -> None:
    """Email a password reset link if the account exists (always returns quietly, so emails can't be probed)."""
    normalized_email = email.strip().lower()
    user = platform_db.query(User).filter(User.email == normalized_email).first()
    if user is None:
        # Don't reveal whether email exists
        return
    raw_token = secrets.token_urlsafe(32)
    token_row = PasswordResetToken(
        user_id=user.id,
        token_hash=sha256_hex(raw_token),
        expires_at=utcnow() + timedelta(hours=1),
    )
    platform_db.add(token_row)
    platform_db.commit()
    account_emails.queue_password_reset_email(platform_db, user.email, user.full_name, raw_token)


def reset_password(platform_db: Session, token: str, new_password: str) -> User:
    """Set a new password from a reset token and sign out every session."""
    token_hash = sha256_hex(token)
    row = platform_db.query(PasswordResetToken).filter(
        PasswordResetToken.token_hash == token_hash
    ).first()
    if row is None or row.consumed_at is not None:
        raise VhealthError(400, "invalid_token", "Invalid or already used reset token")
    if ensure_utc(row.expires_at) <= utcnow():
        raise VhealthError(400, "token_expired", "Reset token has expired")

    user = platform_db.query(User).filter(User.id == row.user_id).first()
    if user is None:
        raise VhealthError(404, "not_found", "User not found")

    user.password_hash = hash_password(new_password)
    row.consumed_at = utcnow()

    # Revoke all sessions
    platform_db.query(UserSession).filter(
        UserSession.user_id == user.id, UserSession.revoked_at.is_(None)
    ).update({"revoked_at": utcnow()})
    platform_db.commit()
    return user


def rotate_user_session(platform_db: Session, raw_refresh: str) -> tuple[User, str, str] | None:
    """Rotate a hosted-login session refresh token.

    Returns None when the token is not a user session (callers fall back to the
    legacy refresh_tokens table). Each use revokes the presented token and issues
    a new one in the same family; presenting a revoked token again is treated as
    reuse and revokes the whole family.
    """
    row = platform_db.query(UserSession).filter(
        UserSession.refresh_token_hash == sha256_hex(raw_refresh)
    ).first()
    if row is None:
        return None
    now = utcnow()
    if row.revoked_at is not None:
        if row.reuse_detected_at is None:
            row.reuse_detected_at = now
        platform_db.query(UserSession).filter(
            UserSession.token_family_id == row.token_family_id,
            UserSession.revoked_at.is_(None),
        ).update({"revoked_at": now})
        platform_db.commit()
        raise VhealthError(401, "unauthorized", "Invalid or expired refresh token")
    if ensure_utc(row.expires_at) <= now:
        raise VhealthError(401, "unauthorized", "Invalid or expired refresh token")
    user = platform_db.query(User).filter(User.id == row.user_id).first()
    if user is None or not user.is_active:
        raise VhealthError(401, "unauthorized", "Invalid or inactive account")
    row.revoked_at = now
    row.last_used_at = now
    access_token, new_raw = _issue_session(
        platform_db, user, user_agent=row.user_agent, ip=row.ip, family_id=row.token_family_id
    )
    return user, access_token, new_raw


def revoke_session_by_token(platform_db: Session, user_id: int, raw_refresh: str) -> None:
    """Revoke the hosted-login session that owns raw_refresh (logout). No-op if unknown."""
    row = platform_db.query(UserSession).filter(
        UserSession.refresh_token_hash == sha256_hex(raw_refresh),
        UserSession.user_id == user_id,
    ).first()
    if row is not None and row.revoked_at is None:
        row.revoked_at = utcnow()
        platform_db.commit()


def revoke_session(platform_db: Session, user_id: int, session_id: int) -> None:
    """Sign out one of the user's sessions."""
    session_row = platform_db.query(UserSession).filter(
        UserSession.id == session_id, UserSession.user_id == user_id
    ).first()
    if session_row is None:
        raise VhealthError(404, "not_found", "Session not found")
    if session_row.revoked_at is None:
        session_row.revoked_at = utcnow()
        platform_db.commit()


def revoke_all_sessions(platform_db: Session, user_id: int) -> None:
    """Sign out all of the user's sessions."""
    platform_db.query(UserSession).filter(
        UserSession.user_id == user_id, UserSession.revoked_at.is_(None)
    ).update({"revoked_at": utcnow()})
    platform_db.commit()


def enroll_mfa(platform_db: Session, user: User) -> tuple[str, str, list[str]]:
    """Start authenticator setup: returns (secret, otpauth QR URI, recovery codes); active after ``confirm_mfa``."""
    import pyotp

    secret = pyotp.random_base32()
    totp = pyotp.TOTP(secret)
    qr_uri = totp.provisioning_uri(name=user.email, issuer_name="Vhealth")
    recovery_codes = [secrets.token_hex(4) for _ in range(10)]
    recovery_hashes = [sha256_hex(c) for c in recovery_codes]

    cred = MfaCredential(
        user_id=user.id,
        type="totp",
        secret_encrypted=encrypt_secret(secret),
        recovery_codes_hash_json=recovery_hashes,
    )
    platform_db.add(cred)
    platform_db.commit()
    return secret, qr_uri, recovery_codes


def confirm_mfa(platform_db: Session, user: User, code: str) -> None:
    """Turn MFA on after checking a code from the new authenticator. Raises VhealthError(400) if wrong."""
    import pyotp

    cred = platform_db.query(MfaCredential).filter(
        MfaCredential.user_id == user.id, MfaCredential.confirmed_at.is_(None)
    ).first()
    if cred is None:
        raise VhealthError(404, "not_found", "No pending MFA enrollment")
    totp = pyotp.TOTP(decrypt_secret(cred.secret_encrypted))
    if not totp.verify(code, valid_window=1):
        raise VhealthError(401, "invalid_mfa", "Invalid MFA code")
    cred.confirmed_at = utcnow()
    platform_db.commit()


def link_oauth_account(
    platform_db: Session, user: User, provider: str, provider_user_id: str, email: str
) -> OAuthAccount:
    """Link a social login (e.g. Google) to the user, or return the existing link."""
    existing = platform_db.query(OAuthAccount).filter(
        OAuthAccount.provider == provider,
        OAuthAccount.provider_user_id == provider_user_id,
    ).first()
    if existing is not None:
        if existing.user_id != user.id:
            raise VhealthError(409, "account_conflict", "This identity is linked to another account")
        return existing
    # Check if email matches an existing user
    if email.strip().lower() == user.email.strip().lower():
        account = OAuthAccount(
            user_id=user.id, provider=provider, provider_user_id=provider_user_id, email=email
        )
        platform_db.add(account)
        platform_db.commit()
        return account
    # Link to existing user with same verified email
    other_user = platform_db.query(User).filter(User.email == email.strip().lower()).first()
    if other_user is not None and other_user.email_verified_at is not None:
        account = OAuthAccount(
            user_id=other_user.id, provider=provider, provider_user_id=provider_user_id, email=email
        )
        platform_db.add(account)
        platform_db.commit()
        return account
    account = OAuthAccount(
        user_id=user.id, provider=provider, provider_user_id=provider_user_id, email=email
    )
    platform_db.add(account)
    platform_db.commit()
    return account


def grant_platform_role(platform_db: Session, user_id: int, role: str, granted_by: int | None = None) -> None:
    """Give a user a platform role for the admin site (idempotent)."""
    existing = platform_db.query(UserRole).filter(
        UserRole.user_id == user_id, UserRole.role == role
    ).first()
    if existing is None:
        platform_db.add(UserRole(user_id=user_id, role=role, granted_by=granted_by))
        platform_db.commit()


def has_platform_role(platform_db: Session, user_id: int, role: str) -> bool:
    """Whether the user holds this platform role."""
    return platform_db.query(UserRole).filter(
        UserRole.user_id == user_id, UserRole.role == role
    ).first() is not None