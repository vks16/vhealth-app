"""API sign-in for apps and scripts (/auth): JWT access tokens with rotating refresh tokens, password changes and personal access tokens."""
from __future__ import annotations

from datetime import timedelta

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.errors import VhealthError
from app.core.security import (
    create_access_token,
    ensure_utc,
    generate_pat_token,
    generate_refresh_token,
    hash_password,
    sha256_hex,
    utcnow,
    verify_password,
)
from app.models.domain import UserNutritionProfile
from app.models.identity import UserSession
from app.services import identity_service
from app.models.platform import PersonalAccessToken, RefreshToken, UsageMeter, User, UserStorageSettings
from app.schemas.auth import (
    AuthTokenResponse,
    ChangePasswordRequest,
    LoginRequest,
    PatCreateRequest,
    PatCreateResponse,
    PatOut,
    RegisterRequest,
    UserMePatch,
    UserOut,
)


def build_user_out(user: User, storage_mode: str = "platform") -> UserOut:
    """The user as the API returns them, with their storage mode."""
    return UserOut(
        id=user.id,
        email=user.email,
        full_name=user.full_name,
        timezone=user.timezone,
        unit_system=user.unit_system,
        plan_tier=user.plan_tier,
        storage_mode=storage_mode,
        is_admin=user.is_admin,
        email_verified=user.email_verified_at is not None,
        brand_display_name=user.brand_display_name,
        brand_logo_url=user.brand_logo_url,
        brand_primary_color=user.brand_primary_color,
    )


def _issue_session_tokens(platform_db: Session, user: User, storage_mode: str) -> AuthTokenResponse:
    """Create a session and return a new access token and refresh token for it."""
    settings = get_settings()
    access_token, expires_in = create_access_token(user.id)
    raw_refresh = generate_refresh_token()
    refresh_row = RefreshToken(
        user_id=user.id,
        token_hash=sha256_hex(raw_refresh),
        expires_at=utcnow() + timedelta(days=settings.refresh_token_expire_days),
    )
    platform_db.add(refresh_row)
    platform_db.commit()
    return AuthTokenResponse(
        user=build_user_out(user, storage_mode=storage_mode),
        access_token=access_token,
        refresh_token=raw_refresh,
        token_type="bearer",
        expires_in=expires_in,
    )


def register_user(platform_db: Session, payload: RegisterRequest) -> AuthTokenResponse:
    """Create an account (legacy /auth/register) and sign it in."""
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
    )
    platform_db.add(user)
    platform_db.flush()

    mk = utcnow().strftime("%Y-%m")
    platform_db.add(UserStorageSettings(user_id=user.id, storage_mode="platform"))
    platform_db.add(UsageMeter(user_id=user.id, mcp_calls_month_key=mk, llm_parses_month_key=mk))
    platform_db.add(UserNutritionProfile(user_id=user.id, allergies_json=[]))
    platform_db.flush()

    tokens = _issue_session_tokens(platform_db, user, storage_mode="platform")
    identity_service.resend_verification_email(platform_db, user)
    return tokens


def login_user(platform_db: Session, payload: LoginRequest) -> AuthTokenResponse:
    """Check email, password and (when enabled) the MFA code and return tokens. Raises VhealthError(401) when one is wrong."""
    normalized_email = payload.email.strip().lower()
    user = platform_db.query(User).filter(User.email == normalized_email).first()
    if user is None or not verify_password(payload.password, user.password_hash):
        raise VhealthError(401, "invalid_credentials", "Invalid credentials")
    identity_service.require_active(user)
    identity_service.check_mfa(platform_db, user, payload.mfa_code)

    storage = (
        platform_db.query(UserStorageSettings).filter(UserStorageSettings.user_id == user.id).first()
    )
    mode = storage.storage_mode if storage else "platform"
    return _issue_session_tokens(platform_db, user, storage_mode=mode)


def rotate_refresh_token(platform_db: Session, raw_refresh_token: str) -> AuthTokenResponse:
    """Swap a refresh token for new tokens; reusing an old token revokes its whole family (theft protection)."""
    token_hash = sha256_hex(raw_refresh_token)
    row = platform_db.query(RefreshToken).filter(RefreshToken.token_hash == token_hash).first()
    now = utcnow()
    if row is None:
        # Not a legacy token: try a hosted-login session from /api/v1/account/login.
        rotated = identity_service.rotate_user_session(platform_db, raw_refresh_token)
        if rotated is None:
            raise VhealthError(401, "unauthorized", "Invalid or expired refresh token")
        user, access_token, new_refresh = rotated
        storage = (
            platform_db.query(UserStorageSettings).filter(UserStorageSettings.user_id == user.id).first()
        )
        return AuthTokenResponse(
            user=build_user_out(user, storage_mode=storage.storage_mode if storage else "platform"),
            access_token=access_token,
            refresh_token=new_refresh,
            token_type="bearer",
            expires_in=get_settings().jwt_access_token_expire_seconds,
        )
    if row.revoked_at is not None or ensure_utc(row.expires_at) <= now:
        raise VhealthError(401, "unauthorized", "Invalid or expired refresh token")

    user = platform_db.query(User).filter(User.id == row.user_id).first()
    if user is None or not user.is_active:
        raise VhealthError(401, "unauthorized", "Invalid or inactive account")

    row.revoked_at = now
    storage = (
        platform_db.query(UserStorageSettings).filter(UserStorageSettings.user_id == user.id).first()
    )
    mode = storage.storage_mode if storage else "platform"
    return _issue_session_tokens(platform_db, user, storage_mode=mode)


def revoke_refresh_token(platform_db: Session, user_id: int, raw_refresh_token: str) -> None:
    """Sign out the session behind one refresh token."""
    token_hash = sha256_hex(raw_refresh_token)
    row = (
        platform_db.query(RefreshToken)
        .filter(RefreshToken.token_hash == token_hash, RefreshToken.user_id == user_id)
        .first()
    )
    if row is not None and row.revoked_at is None:
        row.revoked_at = utcnow()
        platform_db.commit()
        return
    if row is None:
        identity_service.revoke_session_by_token(platform_db, user_id, raw_refresh_token)


def revoke_all_sessions(platform_db: Session, user_id: int, *, include_pats: bool = False) -> None:
    """Sign out every session, and optionally revoke personal access tokens."""
    now = utcnow()
    platform_db.query(RefreshToken).filter(
        RefreshToken.user_id == user_id, RefreshToken.revoked_at.is_(None)
    ).update({"revoked_at": now})
    # Hosted-login sessions (/api/v1/account/login) live in user_sessions.
    platform_db.query(UserSession).filter(
        UserSession.user_id == user_id, UserSession.revoked_at.is_(None)
    ).update({"revoked_at": now})
    if include_pats:
        platform_db.query(PersonalAccessToken).filter(
            PersonalAccessToken.user_id == user_id, PersonalAccessToken.revoked_at.is_(None)
        ).update({"revoked_at": now})
    platform_db.commit()


def change_password(platform_db: Session, user: User, payload: ChangePasswordRequest) -> None:
    """Change the password after checking the current one; other sessions are signed out."""
    if not verify_password(payload.current_password, user.password_hash):
        raise VhealthError(401, "invalid_credentials", "Current password is incorrect")
    user.password_hash = hash_password(payload.new_password)
    platform_db.commit()


def update_me(platform_db: Session, user: User, payload: UserMePatch, storage_mode: str) -> UserOut:
    """Edit the user's name, timezone or units."""
    if payload.full_name is not None:
        user.full_name = payload.full_name.strip()
    if payload.timezone is not None:
        user.timezone = payload.timezone
    if payload.unit_system is not None:
        user.unit_system = payload.unit_system
    platform_db.commit()
    platform_db.refresh(user)
    return build_user_out(user, storage_mode=storage_mode)


def create_pat(platform_db: Session, user: User, payload: PatCreateRequest) -> PatCreateResponse:
    """Create a personal access token; the full token is returned only now."""
    raw, prefix, digest = generate_pat_token()
    expires_at = (
        utcnow() + timedelta(days=payload.expires_in_days)
        if payload.expires_in_days is not None
        else None
    )
    clean_scopes = sorted({s.strip() for s in payload.scopes if s.strip()})
    pat = PersonalAccessToken(
        user_id=user.id,
        name=payload.name.strip(),
        token_prefix=prefix,
        token_hash=digest,
        scopes_json=clean_scopes,
        expires_at=expires_at,
    )
    platform_db.add(pat)
    platform_db.commit()
    platform_db.refresh(pat)
    return PatCreateResponse(
        id=pat.id,
        name=pat.name,
        token_prefix=pat.token_prefix,
        scopes=list(pat.scopes_json or []),
        last_used_at=pat.last_used_at,
        expires_at=pat.expires_at,
        revoked_at=pat.revoked_at,
        created_at=pat.created_at,
        token=raw,
    )


def list_pats(platform_db: Session, user_id: int) -> list[PatOut]:
    """The user's personal access tokens (without the tokens themselves)."""
    rows = (
        platform_db.query(PersonalAccessToken)
        .filter(PersonalAccessToken.user_id == user_id)
        .order_by(PersonalAccessToken.id.desc())
        .all()
    )
    return [
        PatOut(
            id=r.id,
            name=r.name,
            token_prefix=r.token_prefix,
            scopes=list(r.scopes_json or []),
            last_used_at=r.last_used_at,
            expires_at=r.expires_at,
            revoked_at=r.revoked_at,
            created_at=r.created_at,
        )
        for r in rows
    ]


def revoke_pat(platform_db: Session, user_id: int, token_id: int) -> None:
    """Revoke one personal access token."""
    row = (
        platform_db.query(PersonalAccessToken)
        .filter(PersonalAccessToken.id == token_id, PersonalAccessToken.user_id == user_id)
        .first()
    )
    if row is None:
        raise VhealthError(404, "not_found", "Personal access token not found")
    if row.revoked_at is None:
        row.revoked_at = utcnow()
        platform_db.commit()
