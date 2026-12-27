"""OAuth 2.0 / OpenID Connect provider endpoints (/oauth): authorize with PKCE, token, revoke, userinfo, discovery and JWKS."""
from __future__ import annotations


from fastapi import APIRouter, Depends, Form, HTTPException, Request, Response
from fastapi.responses import JSONResponse, RedirectResponse
from urllib.parse import parse_qsl, quote, urlencode, urlsplit, urlunsplit
from sqlalchemy.orm import Session

from app.api.deps import OAUTH_SCOPES, authenticate_bearer, get_platform_db
from app.core.security import decode_access_token
from app.api.hosted_session import check_csrf_token, make_csrf_token, session_user
from app.api.pages import _render
from app.models.organization import Organization
from app.core.config import get_settings
from app.core.errors import VhealthError
from app.core.rate_limit import rate_limiter
from app.services import branding_service, oauth_service

router = APIRouter(prefix="/oauth", tags=["oauth"])


SCOPE_LABELS = {
    "profile:read": "See your profile (name, goals, preferences)",
    "profile:write": "Update your profile",
    "nutrition:read": "See your meals and nutrition",
    "nutrition:write": "Log and edit meals",
    "exercise:read": "See your exercise logs",
    "exercise:write": "Log and edit exercise",
    "body:read": "See your body metrics (weight, body fat)",
    "body:write": "Log body metrics",
    "habits:read": "See your habit check-ins",
    "habits:write": "Log habit check-ins",
    "dashboard:read": "See your dashboard summaries",
    "mcp": "Use your account from an AI agent (MCP)",
    "offline_access": "Stay connected when you are not using it",
}


class _AuthzError(Exception):
    """An authorization error to send back to the app's redirect URI (or show, when the redirect isn't trusted)."""
    def __init__(self, error: str, description: str, redirectable: bool):
        """An OAuth error code, its description and whether it may be sent to the app's redirect URI."""
        super().__init__(description)
        self.error, self.description, self.redirectable = error, description, redirectable


def _with_params(uri: str, **params: str | None) -> str:
    """Add query parameters to a URL, keeping the existing ones."""
    parts = urlsplit(uri)
    query = parse_qsl(parts.query, keep_blank_values=True)
    query += [(k, v) for k, v in params.items() if v is not None]
    return urlunsplit(parts._replace(query=urlencode(query)))


def _validate_authorize(
    platform_db: Session, client_id: str, redirect_uri: str, response_type: str, scope: str,
    state: str, code_challenge: str | None, code_challenge_method: str | None,
):
    """RFC 6749 §4.1.1 checks. Client/redirect problems are shown to the user; the rest
    go back to the (now trusted) redirect URI."""
    try:
        app = oauth_service.validate_client(platform_db, client_id, redirect_uri)
    except VhealthError as exc:
        raise _AuthzError(exc.code, exc.message, redirectable=False) from exc
    if response_type != "code":
        raise _AuthzError("unsupported_response_type", "Only response_type=code is supported", True)
    if not state:
        raise _AuthzError("invalid_request", "state parameter is required", True)
    requested = [x for x in scope.split() if x] or list(app.scopes_json or [])
    if not requested:
        raise _AuthzError("invalid_scope", "This app has no scopes configured", True)
    unknown = set(requested) - OAUTH_SCOPES
    if unknown:
        raise _AuthzError("invalid_scope", f"Unknown scope: {' '.join(sorted(unknown))}", True)
    if not set(requested).issubset(set(app.scopes_json or [])):
        raise _AuthzError("invalid_scope", "Requested scopes exceed the app's allowed scopes", True)
    if code_challenge and (code_challenge_method or "S256") != "S256":
        raise _AuthzError("invalid_request", "Only code_challenge_method=S256 is supported", True)
    if app.is_public and not code_challenge:
        raise _AuthzError("invalid_request", "Public clients must use PKCE (code_challenge, S256)", True)
    return app, sorted(set(requested))


def _authz_failure(request: Request, redirect_uri: str, state: str, err: _AuthzError):
    """Redirect an authorization error to the app (``error``, ``state``), or show it if the redirect URI is invalid."""
    if err.redirectable:
        return RedirectResponse(
            _with_params(redirect_uri, error=err.error, error_description=err.description, state=state or None),
            status_code=303,
        )
    page = _render(request, "message.html", {"title": "Can't connect this app", "message": err.description})
    page.status_code = 400
    return page


def _issue_code_redirect(platform_db: Session, app, user, redirect_uri, scopes, state, code_challenge, method):
    """Create an authorization code for the consented scopes and redirect back to the app with it."""
    code = oauth_service.create_authorization_code(
        platform_db, app, user.id, redirect_uri, scopes,
        code_challenge=code_challenge or None,
        code_challenge_method=(method or "S256") if code_challenge else None,
    )
    return RedirectResponse(_with_params(redirect_uri, code=code, state=state), status_code=303)


@router.get("/authorize")
def authorize(
    request: Request,
    client_id: str,
    redirect_uri: str,
    response_type: str = "code",
    scope: str = "",
    state: str = "",
    code_challenge: str | None = None,
    code_challenge_method: str | None = None,
    platform_db: Session = Depends(get_platform_db),
):
    """Start authorization: check the app, redirect URI, scopes and PKCE, then show sign-in or the consent page."""
    settings = get_settings()
    ip = request.client.host if request.client else "unknown"
    rate_limiter.check(f"oauth_authz:{ip}", settings.rl_oauth_authorize_limit, settings.rl_oauth_authorize_window_seconds)
    try:
        app, scopes = _validate_authorize(
            platform_db, client_id, redirect_uri, response_type, scope, state, code_challenge, code_challenge_method
        )
    except _AuthzError as err:
        return _authz_failure(request, redirect_uri, state, err)

    user = session_user(request, platform_db)
    if user is None:
        here = f"{request.url.path}?{request.url.query}"
        return RedirectResponse(f"/account/login?next={quote(here, safe='')}", status_code=303)
    if settings.email_verification_required and user.email_verified_at is None:
        return _render(request, "message.html", {
            "title": "Verify your email first",
            "message": f"Confirm {user.email} using the link we emailed you, then try connecting {app.name} again.",
            "link_url": "/account", "link_text": "Go to your account",
        })

    # Already granted these scopes (incremental consent asks only for new ones).
    if oauth_service.authorization_covers(platform_db, app.id, user.id, scopes):
        return _issue_code_redirect(platform_db, app, user, redirect_uri, scopes, state, code_challenge, code_challenge_method)

    org = platform_db.query(Organization).filter(Organization.id == app.org_id).first()
    return _render(request, "consent.html", {
        "app_name": app.name, "org_name": org.name if org else None, "user_email": user.email,
        "brand": branding_service.org_brand(platform_db, org),
        "scope_labels": [SCOPE_LABELS.get(x, x) for x in scopes], "scope": " ".join(scopes),
        "client_id": client_id, "redirect_uri": redirect_uri, "state": state,
        "code_challenge": code_challenge, "code_challenge_method": code_challenge_method,
        "csrf": make_csrf_token(user, f"consent:{client_id}"), "action": request.url.path,
    })


@router.post("/authorize")
def authorize_decision(
    request: Request,
    client_id: str = Form(...),
    redirect_uri: str = Form(...),
    scope: str = Form(""),
    state: str = Form(""),
    code_challenge: str = Form(""),
    code_challenge_method: str = Form(""),
    decision: str = Form(...),
    csrf: str = Form(""),
    platform_db: Session = Depends(get_platform_db),
):
    """The user's answer on the consent page: allow (issue a code) or deny (error to the app)."""
    try:
        app, scopes = _validate_authorize(
            platform_db, client_id, redirect_uri, "code", scope, state, code_challenge or None, code_challenge_method or None
        )
    except _AuthzError as err:
        return _authz_failure(request, redirect_uri, state, err)
    user = session_user(request, platform_db)
    if user is None:
        return _render(request, "message.html", {
            "title": "Session expired", "message": "Sign in again and reconnect the app.",
            "link_url": "/account/login", "link_text": "Sign in",
        })
    try:
        check_csrf_token(csrf, user, f"consent:{client_id}")
    except VhealthError as exc:
        page = _render(request, "message.html", {"title": "Can't connect this app", "message": exc.message})
        page.status_code = 403
        return page
    if get_settings().email_verification_required and user.email_verified_at is None:
        return _authz_failure(request, redirect_uri, state, _AuthzError("access_denied", "Email not verified", True))
    if decision != "allow":
        return _authz_failure(request, redirect_uri, state, _AuthzError("access_denied", "The user denied access", True))
    return _issue_code_redirect(platform_db, app, user, redirect_uri, scopes, state, code_challenge, code_challenge_method)


@router.post("/token")
async def token(
    request: Request,
    grant_type: str = Form(...),
    client_id: str = Form(...),
    client_secret: str = Form(None),
    code: str = Form(None),
    redirect_uri: str = Form(None),
    code_verifier: str = Form(None),
    refresh_token: str = Form(None),
    scope: str = Form(None),
    platform_db: Session = Depends(get_platform_db),
):
    """Exchange an authorization code (with the PKCE verifier) or a refresh token for tokens."""
    settings = get_settings()
    ip = request.client.host if request.client else "unknown"
    rate_limiter.check(f"oauth_token:{ip}", settings.rl_oauth_token_limit, settings.rl_oauth_token_window_seconds)

    try:
        if grant_type == "authorization_code":
            if not code or not redirect_uri:
                raise VhealthError(400, "invalid_request", "code and redirect_uri required")
            result = oauth_service.exchange_code(
                platform_db, client_id, client_secret, code, redirect_uri, code_verifier
            )
            return result
        elif grant_type == "refresh_token":
            if not refresh_token:
                raise VhealthError(400, "invalid_request", "refresh_token required")
            result = oauth_service.refresh_tokens(platform_db, client_id, client_secret, refresh_token)
            return result
        elif grant_type == "client_credentials":
            if not client_secret:
                raise VhealthError(400, "invalid_request", "client_secret required")
            scopes = [s for s in (scope or "").split() if s]
            result = oauth_service.client_credentials_token(platform_db, client_id, client_secret, scopes)
            return result
        else:
            raise VhealthError(400, "unsupported_grant_type", f"Grant type '{grant_type}' not supported")
    except VhealthError as exc:
        return JSONResponse(
            status_code=exc.status_code,
            content={"error": exc.code, "error_description": exc.message},
        )


@router.post("/revoke")
async def revoke(
    request: Request,
    token: str = Form(...),
    token_type_hint: str = Form(None),
    client_id: str = Form(...),
    client_secret: str = Form(None),
    platform_db: Session = Depends(get_platform_db),
):
    """Revoke a refresh or access token (RFC 7009); always 200."""
    settings = get_settings()
    ip = request.client.host if request.client else "unknown"
    rate_limiter.check(f"oauth_revoke:{ip}", settings.rl_oauth_revoke_limit, settings.rl_oauth_revoke_window_seconds)

    try:
        app = oauth_service.validate_client(platform_db, client_id)
        if not app.is_public:
            if client_secret is None or __import__("app.core.security", fromlist=["sha256_hex"]).sha256_hex(client_secret) != app.client_secret_hash:
                raise VhealthError(401, "invalid_client", "Invalid client secret")
        oauth_service.revoke_token(platform_db, token, token_type_hint)
        return Response(status_code=200)
    except VhealthError as exc:
        return JSONResponse(
            status_code=exc.status_code,
            content={"error": exc.code, "error_description": exc.message},
        )


@router.get("/userinfo")
def userinfo(request: Request, platform_db: Session = Depends(get_platform_db)):
    """The signed-in user's claims for the token's scopes."""
    # Extract bearer token
    auth_header = request.headers.get("authorization", "")
    if not auth_header.lower().startswith("bearer "):
        raise HTTPException(status_code=401, detail="Missing bearer token")
    token = auth_header[7:]
    try:
        payload = decode_access_token(token)
        user_id_str = str(payload.get("sub", ""))
        if user_id_str.startswith("org:"):
            return {"sub": user_id_str, "org_id": int(user_id_str.split(":")[1])}
        # Same checks as API calls: app active, grant not revoked.
        ctx = authenticate_bearer(token, platform_db)
    except VhealthError:
        raise HTTPException(status_code=401, detail="Invalid token", headers={"WWW-Authenticate": "Bearer"})
    scopes = sorted(ctx.scopes or []) if ctx.auth_kind == "oauth" else ["profile:read"]
    return oauth_service.get_userinfo(platform_db, ctx.user.id, scopes)


@router.get("/.well-known/oauth-authorization-server")
def discovery():
    """OAuth/OIDC metadata: endpoint URLs, supported scopes and methods."""
    settings = get_settings()
    base = settings.oauth_issuer
    # Endpoints live under the API prefix (e.g. /api/v1/oauth/token), not the issuer root.
    oauth_base = f"{base.rstrip('/')}{settings.api_v1_prefix}{router.prefix}"
    return {
        "issuer": base,
        "authorization_endpoint": f"{oauth_base}/authorize",
        "token_endpoint": f"{oauth_base}/token",
        "revocation_endpoint": f"{oauth_base}/revoke",
        "userinfo_endpoint": f"{oauth_base}/userinfo",
        "jwks_uri": f"{oauth_base}/.well-known/jwks.json",
        "response_types_supported": ["code"],
        "grant_types_supported": ["authorization_code", "refresh_token", "client_credentials"],
        "token_endpoint_auth_methods_supported": ["client_secret_post", "none"],
        "code_challenge_methods_supported": ["S256"],
        "scopes_supported": sorted(OAUTH_SCOPES),
    }


@router.get("/.well-known/jwks.json")
def jwks():
    """Public keys that verify tokens we sign."""
    # Empty: tokens are signed with HS256, so there is no public key to publish.
    return {"keys": []}