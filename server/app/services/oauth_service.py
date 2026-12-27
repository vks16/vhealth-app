"""OAuth 2.0 provider: authorization codes with PKCE, token exchange and refresh, consent records and signing keys."""
from __future__ import annotations

import secrets
import uuid
from datetime import timedelta
from typing import Any

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.errors import VhealthError
from app.core.security import (
    ensure_utc,
    sha256_hex,
    utcnow,
)
from app.models.oauth import (
    AppAuthorization,
    DeveloperApp,
    OAuthAuthorizationCode,
    OAuthRefreshToken,
)


def _generate_code() -> str:
    """A random authorization code (returned once, stored as a hash)."""
    return secrets.token_urlsafe(32)


def _generate_client_secret() -> str:
    """A random client secret for an app (shown once, stored as a hash)."""
    return f"vhs_{secrets.token_urlsafe(32)}"


def _generate_client_id() -> str:
    """A public client id for a new app."""
    return f"vhc_{secrets.token_urlsafe(16)}"


def register_app(
    platform_db: Session,
    org_id: int,
    created_by: int,
    name: str,
    redirect_uris: list[str],
    scopes: list[str],
    is_public: bool = False,
    description: str | None = None,
    logo_url: str | None = None,
) -> tuple[DeveloperApp, str]:
    """Create a developer app. Returns (app, raw_secret)."""
    client_id = _generate_client_id()
    raw_secret = _generate_client_secret()
    secret_hash = sha256_hex(raw_secret)

    app = DeveloperApp(
        org_id=org_id,
        client_id=client_id,
        client_secret_hash=secret_hash,
        name=name.strip(),
        description=description,
        logo_url=logo_url,
        redirect_uris_json=redirect_uris,
        scopes_json=scopes,
        is_public=is_public,
        status="active",
        created_by=created_by,
    )
    platform_db.add(app)
    platform_db.commit()
    platform_db.refresh(app)
    return app, raw_secret


def validate_client(
    platform_db: Session, client_id: str, redirect_uri: str | None = None
) -> DeveloperApp:
    """Validate a client by client_id. Optionally validate redirect_uri."""
    app = platform_db.query(DeveloperApp).filter(
        DeveloperApp.client_id == client_id,
        DeveloperApp.status == "active",
    ).first()
    if app is None:
        raise VhealthError(400, "invalid_client", "Unknown or inactive client")
    from app.models.organization import Organization
    org = platform_db.query(Organization).filter(Organization.id == app.org_id).first()
    if org is not None and org.status == "suspended":
        raise VhealthError(400, "invalid_client", "This app is unavailable")
    if redirect_uri is not None and redirect_uri not in (app.redirect_uris_json or []):
        raise VhealthError(400, "invalid_redirect_uri", "Redirect URI not registered")
    return app


def validate_pkce(code_challenge: str | None, code_challenge_method: str | None, code_verifier: str | None) -> bool:
    """Validate PKCE. Returns True if valid."""
    if code_challenge is None:
        return True  # PKCE not required if no challenge
    if code_challenge_method != "S256":
        return False
    if not code_verifier:
        return False
    import hashlib, base64
    digest = hashlib.sha256(code_verifier.encode("ascii")).digest()
    computed = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    return computed == code_challenge


def authorization_covers(platform_db: Session, app_id: int, user_id: int, scopes: list[str]) -> bool:
    """True when the user already granted this app every scope in `scopes` (and has not revoked)."""
    auth = platform_db.query(AppAuthorization).filter(
        AppAuthorization.app_id == app_id,
        AppAuthorization.user_id == user_id,
        AppAuthorization.revoked_at.is_(None),
    ).first()
    return auth is not None and set(scopes).issubset(set(auth.scopes_json or []))


def create_authorization_code(
    platform_db: Session,
    app: DeveloperApp,
    user_id: int,
    redirect_uri: str,
    scopes: list[str],
    code_challenge: str | None = None,
    code_challenge_method: str | None = None,
) -> str:
    """Create a single-use authorization code. Returns raw code."""
    raw_code = _generate_code()
    code_row = OAuthAuthorizationCode(
        code_hash=sha256_hex(raw_code),
        app_id=app.id,
        user_id=user_id,
        redirect_uri=redirect_uri,
        scopes_json=scopes,
        code_challenge=code_challenge,
        code_challenge_method=code_challenge_method,
        expires_at=utcnow() + timedelta(minutes=10),
    )
    platform_db.add(code_row)

    # Record/merge authorization
    auth = platform_db.query(AppAuthorization).filter(
        AppAuthorization.app_id == app.id,
        AppAuthorization.user_id == user_id,
    ).first()
    if auth is None:
        auth = AppAuthorization(app_id=app.id, user_id=user_id, scopes_json=scopes)
        platform_db.add(auth)
    else:
        # Merge scopes (incremental consent)
        existing = set(auth.scopes_json or [])
        merged = list(existing | set(scopes))
        auth.scopes_json = merged
        auth.revoked_at = None
    platform_db.commit()
    return raw_code


def create_oauth_access_token(
    *,
    subject: str,
    client_id: str,
    org_id: int | None,
    scopes: list[str],
) -> tuple[str, int]:
    """Sign an OAuth access token with its client, organization and scope claims; returns (token, expires in seconds)."""
    import jwt

    settings = get_settings()
    now = utcnow()
    payload = {
        "sub": subject,
        "type": "access",
        "client_id": client_id,
        "org_id": org_id,
        "scope": " ".join(scopes),
        "aud": settings.oauth_issuer,
        "iss": settings.oauth_issuer,
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(seconds=settings.jwt_access_token_expire_seconds)).timestamp()),
        "jti": str(uuid.uuid4()),
    }
    return jwt.encode(payload, settings.jwt_secret, algorithm="HS256"), settings.jwt_access_token_expire_seconds


def exchange_code(
    platform_db: Session,
    client_id: str,
    client_secret: str | None,
    code: str,
    redirect_uri: str,
    code_verifier: str | None = None,
) -> dict[str, Any]:
    """Exchange authorization code for tokens."""
    app = validate_client(platform_db, client_id)
    if not app.is_public:
        if client_secret is None or sha256_hex(client_secret) != app.client_secret_hash:
            raise VhealthError(401, "invalid_client", "Invalid client secret")

    code_hash = sha256_hex(code)
    code_row = platform_db.query(OAuthAuthorizationCode).filter(
        OAuthAuthorizationCode.code_hash == code_hash,
        OAuthAuthorizationCode.app_id == app.id,
    ).first()
    if code_row is None or code_row.consumed_at is not None:
        raise VhealthError(400, "invalid_grant", "Invalid or already used authorization code")
    if ensure_utc(code_row.expires_at) <= utcnow():
        raise VhealthError(400, "invalid_grant", "Authorization code expired")
    if code_row.redirect_uri != redirect_uri:
        raise VhealthError(400, "invalid_grant", "Redirect URI mismatch")

    # PKCE validation
    if not validate_pkce(code_row.code_challenge, code_row.code_challenge_method, code_verifier):
        raise VhealthError(400, "invalid_grant", "PKCE verification failed")

    # Mark consumed
    code_row.consumed_at = utcnow()

    # Refresh tokens only when the user granted offline_access.
    raw_refresh = None
    if "offline_access" in (code_row.scopes_json or []):
        raw_refresh = secrets.token_urlsafe(48)
        platform_db.add(OAuthRefreshToken(
            token_hash=sha256_hex(raw_refresh),
            token_family_id=str(uuid.uuid4()),
            app_id=app.id,
            user_id=code_row.user_id,
            authorization_id=code_row.id,
            scopes_json=code_row.scopes_json or [],
            expires_at=utcnow() + timedelta(days=get_settings().oauth_refresh_token_ttl_days),
        ))
    platform_db.commit()

    # Create access token
    access_token, expires_in = create_oauth_access_token(
        subject=str(code_row.user_id),
        client_id=app.client_id,
        org_id=app.org_id,
        scopes=code_row.scopes_json or [],
    )

    result = {
        "access_token": access_token,
        "token_type": "Bearer",
        "expires_in": expires_in,
        "scope": " ".join(code_row.scopes_json or []),
    }
    if raw_refresh:
        result["refresh_token"] = raw_refresh
    return result


def refresh_tokens(
    platform_db: Session,
    client_id: str,
    client_secret: str | None,
    refresh_token: str,
) -> dict[str, Any]:
    """Refresh an access token using a refresh token."""
    app = validate_client(platform_db, client_id)
    if not app.is_public:
        if client_secret is None or sha256_hex(client_secret) != app.client_secret_hash:
            raise VhealthError(401, "invalid_client", "Invalid client secret")

    token_hash = sha256_hex(refresh_token)
    refresh_row = platform_db.query(OAuthRefreshToken).filter(
        OAuthRefreshToken.token_hash == token_hash,
        OAuthRefreshToken.app_id == app.id,
    ).first()
    if refresh_row is None:
        raise VhealthError(400, "invalid_grant", "Invalid refresh token")
    if refresh_row.revoked_at is not None:
        # Reuse detection: revoke entire family
        platform_db.query(OAuthRefreshToken).filter(
            OAuthRefreshToken.token_family_id == refresh_row.token_family_id
        ).update({"revoked_at": utcnow(), "reuse_detected_at": utcnow()})
        platform_db.commit()
        raise VhealthError(400, "invalid_grant", "Refresh token reuse detected; all tokens revoked")
    if ensure_utc(refresh_row.expires_at) <= utcnow():
        raise VhealthError(400, "invalid_grant", "Refresh token expired")

    # Revoke old token
    refresh_row.revoked_at = utcnow()
    refresh_row.last_used_at = utcnow()

    # Issue new refresh token in same family
    raw_refresh = secrets.token_urlsafe(48)
    new_refresh = OAuthRefreshToken(
        token_hash=sha256_hex(raw_refresh),
        token_family_id=refresh_row.token_family_id,
        app_id=app.id,
        user_id=refresh_row.user_id,
        authorization_id=refresh_row.authorization_id,
        scopes_json=refresh_row.scopes_json or [],
        expires_at=utcnow() + timedelta(days=get_settings().oauth_refresh_token_ttl_days),
        rotated_from_id=refresh_row.id,
    )
    platform_db.add(new_refresh)

    # Issue new access token
    access_token, expires_in = create_oauth_access_token(
        subject=str(refresh_row.user_id),
        client_id=app.client_id,
        org_id=app.org_id,
        scopes=refresh_row.scopes_json or [],
    )
    platform_db.commit()

    return {
        "access_token": access_token,
        "token_type": "Bearer",
        "expires_in": expires_in,
        "refresh_token": raw_refresh,
        "scope": " ".join(refresh_row.scopes_json or []),
    }


def revoke_token(platform_db: Session, token: str, token_type_hint: str | None = None) -> None:
    """Revoke an access or refresh token."""
    # Try refresh token
    token_hash = sha256_hex(token)
    refresh_row = platform_db.query(OAuthRefreshToken).filter(
        OAuthRefreshToken.token_hash == token_hash
    ).first()
    if refresh_row is not None and refresh_row.revoked_at is None:
        refresh_row.revoked_at = utcnow()
        platform_db.commit()
        return
    # Access tokens are short-lived; no revocation list for v1


def get_userinfo(platform_db: Session, user_id: int, scopes: list[str]) -> dict[str, Any]:
    """Return userinfo based on granted scopes."""
    from app.models.platform import User
    user = platform_db.query(User).filter(User.id == user_id).first()
    if user is None:
        raise VhealthError(404, "not_found", "User not found")
    info: dict[str, Any] = {"sub": str(user.id)}
    if "profile:read" in scopes:
        info["name"] = user.full_name
        info["email"] = user.email
        info["email_verified"] = user.email_verified_at is not None
    return info


def client_credentials_token(
    platform_db: Session, client_id: str, client_secret: str, scopes: list[str]
) -> dict[str, Any]:
    """Issue an org-scoped access token via client credentials grant."""
    app = validate_client(platform_db, client_id)
    if sha256_hex(client_secret) != app.client_secret_hash:
        raise VhealthError(401, "invalid_client", "Invalid client secret")
    # Validate requested scopes are subset of app's allowed scopes
    allowed = set(app.scopes_json or [])
    requested = set(scopes) if scopes else allowed
    if not requested.issubset(allowed):
        raise VhealthError(400, "invalid_scope", "Requested scopes exceed client allowed scopes")

    access_token, expires_in = create_oauth_access_token(
        subject=f"org:{app.org_id}",
        client_id=app.client_id,
        org_id=app.org_id,
        scopes=sorted(requested),
    )
    return {
        "access_token": access_token,
        "token_type": "Bearer",
        "expires_in": expires_in,
        "scope": " ".join(sorted(requested)),
    }