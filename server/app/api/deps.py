"""FastAPI dependencies for authentication and authorization.

Every request is authenticated by a bearer token: a session access token (JWT), a personal access
token, or an OAuth access token for an app; the result is an :class:`AuthContext`.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Iterator

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session


from app.core.config import get_settings
from app.core.errors import VhealthError
from app.core.rate_limit import rate_limiter
from app.core.security import decode_access_token, ensure_utc, sha256_hex, utcnow
from app.db.session import get_platform_session_factory
from app.models.platform import PersonalAccessToken, User
from app.services.storage_service import get_or_create_storage_settings, open_domain_session

_bearer = HTTPBearer(auto_error=False)


@dataclass
class AuthContext:
    """Who is calling: the user, how they authenticated, the scopes allowed and, for app tokens, which app and organization."""
    user: User
    auth_kind: str  # "jwt" | "pat" | "oauth" | "platform"
    scopes: set[str] | None
    storage_mode: str
    actor_type: str = "user"  # user | app_user | pat | platform_admin
    org_id: int | None = None
    app_id: int | None = None
    client_id: str | None = None


def get_client_ip(request: Request) -> str:
    """The client IP: the first X-Forwarded-For entry (set by the reverse proxy in front), else the connection's."""
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    if request.client and request.client.host:
        return request.client.host
    return "unknown"


def check_login_rate(ip: str, email: str) -> None:
    """Count one sign-in attempt, per address and per account; every sign-in form and endpoint shares both limits.

    Raises VhealthError(429, "rate_limited") once either is used up.
    """
    settings = get_settings()
    account = sha256_hex(email.strip().lower())
    for key in (f"login:{ip}", f"login-account:{account}"):
        rate_limiter.check(key, settings.rl_login_limit, settings.rl_login_window_seconds)


def get_platform_db() -> Iterator[Session]:
    """A platform database session for one request, closed afterwards."""
    factory = get_platform_session_factory()
    db = factory()
    try:
        yield db
    finally:
        db.close()


def authenticate_bearer(
    token: str,
    platform_db: Session,
) -> AuthContext:
    """Resolve a bearer token (JWT, PAT or OAuth token) to an AuthContext. Raises VhealthError(401)."""
    if token.startswith("vhl_"):
        digest = sha256_hex(token)
        pat = (
            platform_db.query(PersonalAccessToken)
            .filter(PersonalAccessToken.token_hash == digest)
            .first()
        )
        now = utcnow()
        if (
            pat is None
            or pat.revoked_at is not None
            or (pat.expires_at is not None and ensure_utc(pat.expires_at) <= now)
        ):
            raise VhealthError(401, "unauthorized", "Invalid, expired, or revoked access token")

        user = platform_db.query(User).filter(User.id == pat.user_id).first()
        if user is None or not user.is_active:
            raise VhealthError(401, "unauthorized", "User account is inactive or missing")

        pat.last_used_at = now
        platform_db.commit()
        storage = get_or_create_storage_settings(platform_db, user.id)
        return AuthContext(
            user=user,
            auth_kind="pat",
            scopes=set(pat.scopes_json or []),
            storage_mode=storage.storage_mode,
        )

    # Try standard JWT decode first (HS256)
    try:
        payload = decode_access_token(token)
    except VhealthError:
        raise
    try:
        user_id_str = str(payload["sub"])
    except (KeyError, TypeError) as exc:
        raise VhealthError(401, "unauthorized", "Invalid access token subject") from exc

    # OAuth app token from the client_credentials grant: sub = "org:{org_id}", no user.
    # It must never act as a person.
    if user_id_str.startswith("org:"):
        raise VhealthError(
            403,
            "app_token_not_allowed",
            "Client-credentials tokens have no user; they cannot call user endpoints",
        )

    # Standard user token (first-party JWT or OAuth user token)
    try:
        user_id = int(user_id_str)
    except (ValueError, TypeError) as exc:
        raise VhealthError(401, "unauthorized", "Invalid access token subject") from exc

    user = platform_db.query(User).filter(User.id == user_id).first()
    if user is None or not user.is_active:
        raise VhealthError(401, "unauthorized", "User account is inactive or missing")

    client_id = payload.get("client_id")
    app_id = org_id = org = None
    if client_id:
        # App tokens stop working as soon as the app is disabled or the user removes access.
        from app.models.oauth import AppAuthorization, DeveloperApp
        app = platform_db.query(DeveloperApp).filter(DeveloperApp.client_id == client_id).first()
        if app is None or app.status != "active":
            raise VhealthError(401, "unauthorized", "This app is disabled")
        from app.models.organization import Organization
        org = platform_db.query(Organization).filter(Organization.id == app.org_id).first()
        if org is not None and org.status == "suspended":
            raise VhealthError(401, "unauthorized", "This app's organization is suspended")
        grant = platform_db.query(AppAuthorization).filter(
            AppAuthorization.app_id == app.id,
            AppAuthorization.user_id == user.id,
            AppAuthorization.revoked_at.is_(None),
        ).first()
        if grant is None:
            raise VhealthError(401, "unauthorized", "Access for this app was revoked")
        app_id, org_id = app.id, app.org_id

    storage = get_or_create_storage_settings(platform_db, user.id)
    scopes_str = payload.get("scope", "")
    return AuthContext(
        user=user,
        auth_kind="oauth" if client_id else "jwt",
        scopes=set(scopes_str.split()) if scopes_str else None,
        storage_mode="remote_sql" if org is not None and org.database_url_encrypted else storage.storage_mode,
        actor_type="app_user" if client_id else "user",
        org_id=org_id,
        app_id=app_id,
        client_id=client_id,
    )


def record_app_traffic(platform_db: Session, ctx: AuthContext, meter: str) -> None:
    """Meter an OAuth app call for its organization (usage page, quotas, MAU)."""
    if ctx.auth_kind != "oauth" or not ctx.org_id:
        return
    from app.services import metering_service
    metering_service.increment_counter(platform_db, ctx.org_id, None, None, meter, 1, "month")
    metering_service.record_mau(platform_db, ctx.org_id, ctx.app_id, ctx.user.id)


# OAuth scopes and the route scopes each one grants.
OAUTH_SCOPE_GRANTS: dict[str, set[str]] = {
    "profile:read": {"profile:read"},
    "profile:write": {"profile:read", "profile:write"},
    "nutrition:read": {"meals:read"},
    "nutrition:write": {"meals:read", "meals:write"},
    "exercise:read": {"exercises:read"},
    "exercise:write": {"exercises:read", "exercises:write"},
    "body:read": {"metrics:read"},
    "body:write": {"metrics:read", "metrics:write"},
    "habits:read": {"habits:read"},
    "habits:write": {"habits:read", "habits:write"},
    "dashboard:read": {"dashboard:read"},
    "mcp": {"mcp"},
}
OAUTH_SCOPES: frozenset[str] = frozenset(OAUTH_SCOPE_GRANTS) | {"offline_access"}


def enforce_scope(ctx: AuthContext, required_scope: str) -> None:
    """Check a delegated token (PAT or OAuth user token) for a route scope.

    First-party session tokens (auth_kind "jwt") carry the user's full rights.
    """
    if ctx.auth_kind == "jwt":
        return
    if ctx.auth_kind == "pat":
        scopes = ctx.scopes or set()
        if "*" in scopes or "full" in scopes or required_scope in scopes:
            return
        # A write scope satisfies the matching read scope (meals:write -> meals:read).
        if required_scope.endswith(":read") and f"{required_scope.split(':')[0]}:write" in scopes:
            return
        raise VhealthError(
            403, "insufficient_scope", f"Personal Access Token lacks required scope '{required_scope}'"
        )
    granted: set[str] = set()
    for scope in ctx.scopes or ():
        granted |= OAUTH_SCOPE_GRANTS.get(scope, set())
    if required_scope not in granted:
        raise VhealthError(
            403, "insufficient_scope", f"App token was not granted access to '{required_scope}'"
        )


# Kept for existing imports.
enforce_pat_scope = enforce_scope


def _resolve_auth(credentials: HTTPAuthorizationCredentials | None, platform_db: Session) -> AuthContext:
    """Read the Authorization header (or the hosted session cookie) and authenticate it."""
    if credentials is None or credentials.scheme.lower() != "bearer" or not credentials.credentials:
        raise VhealthError(401, "unauthorized", "Authentication credentials required")
    ctx = authenticate_bearer(credentials.credentials, platform_db)
    record_app_traffic(platform_db, ctx, "api_request")
    # Enforce per-tier daily REST request quota
    # For org-scoped tokens, check org entitlements; for user tokens, check user
    from app.services.entitlements_service import resolve_entitlements
    owner_type = "organization" if ctx.org_id else "user"
    owner_id = ctx.org_id if ctx.org_id else ctx.user.id
    try:
        daily_limit = resolve_entitlements(platform_db, owner_type, owner_id).limits.get("rest_requests_day", 2000)
        if daily_limit is not None and daily_limit <= 0:
            daily_limit = 2000
    except Exception:
        daily_limit = 2000
    if daily_limit is not None:  # None: the plan has no daily cap
        day_key = utcnow().strftime("%Y-%m-%d")
        rate_limiter.check(f"rest_day:{ctx.user.id}:{day_key}", daily_limit, 86400)
    return ctx


def get_any_auth_context(
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
    platform_db: Session = Depends(get_platform_db),
) -> AuthContext:
    """Any valid token, resolved once per request (so the daily quota counts once).

    Not a route guard on its own: routes use get_auth_context or require_scope on top.
    """
    return _resolve_auth(credentials, platform_db)


def get_auth_context(ctx: AuthContext = Depends(get_any_auth_context)) -> AuthContext:
    """Signed-in session only. Account, token, billing, developer and platform routes use this;
    PATs and OAuth app tokens are limited to routes that declare a scope (require_scope)."""
    if ctx.auth_kind != "jwt":
        raise VhealthError(
            403,
            "session_required",
            "This endpoint needs a signed-in session; personal access tokens and app tokens cannot use it",
        )
    return ctx


def get_current_user(ctx: AuthContext = Depends(get_auth_context)) -> User:
    """The authenticated user (active accounts only)."""
    return ctx.user


def get_current_admin(ctx: AuthContext = Depends(get_auth_context)) -> User:
    """The authenticated user if they're a platform admin, else 403."""
    if not ctx.user.is_admin:
        raise VhealthError(403, "forbidden", "Administrator privileges required")
    return ctx.user


def require_scope(scope: str):
    """Route usable by sessions, PATs with `scope`, and OAuth tokens granted it."""
    def _dep(ctx: AuthContext = Depends(get_any_auth_context)) -> AuthContext:
        """Refuse (403) when the token lacks the required scope."""
        enforce_scope(ctx, scope)
        return ctx

    return _dep


def require_platform_role(min_role: str = "platform_readonly"):
    """Dependency that checks the caller has a platform role at or above min_role."""
    role_rank = {
        "platform_readonly": 0,
        "platform_support": 1,
        "platform_finance": 2,
        "platform_admin": 3,
        "platform_owner": 4,
    }

    def _dep(
        ctx: AuthContext = Depends(get_auth_context),
        platform_db: Session = Depends(get_platform_db),
    ) -> AuthContext:
        """Refuse (403) when the user's platform role is below the required one."""
        from app.models.identity import UserRole
        user_roles = platform_db.query(UserRole).filter(
            UserRole.user_id == ctx.user.id,
        ).all()
        effective_role = max(
            (r.role for r in user_roles),
            key=lambda r: role_rank.get(r, -1),
            default=None,
        )
        # Legacy is_admin fallback
        if effective_role is None and ctx.user.is_admin:
            effective_role = "platform_owner"
        if effective_role is None:
            raise VhealthError(403, "forbidden", "Platform role required")
        if role_rank.get(effective_role, -1) < role_rank.get(min_role, 0):
            raise VhealthError(403, "forbidden", f"Requires {min_role} role or higher")
        ctx.actor_type = "platform_admin"
        return ctx

    return _dep


def get_domain_db(
    ctx: AuthContext = Depends(get_any_auth_context),
    platform_db: Session = Depends(get_platform_db),
) -> Iterator[tuple[Session, str]]:
    """Yield (session, storage_mode) for the caller's health data: platform DB, or an own database (the app's
    organization's when it has one)."""
    with open_domain_session(platform_db, ctx.user.id, ctx.org_id) as pair:
        yield pair
