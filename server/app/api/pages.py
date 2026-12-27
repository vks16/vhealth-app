"""Hosted account pages (server-rendered HTML under /account): sign-in, signup, verification, password reset, Google sign-in and the account page.

Used by the OAuth flow and by people managing their account. Forms carry a CSRF token; the session is an HttpOnly cookie.
"""
from __future__ import annotations

import datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session

from app.api.deps import check_login_rate, get_client_ip, get_platform_db
from app.core.config import get_settings
from app.core.errors import VhealthError
from app.core.security import verify_turnstile
from app.models.domain import UserNutritionProfile
from app.models.platform import User, UserStorageSettings, UsageMeter
from app.schemas.identity import SignupRequest
from app.api.hosted_session import (
    check_csrf_token,
    clear_session_cookie,
    make_csrf_token,
    safe_next,
    session_user,
    set_session_cookie,
)
from app.schemas.auth import PatCreateRequest
from app.services import (audit_service, auth_service, branding_service, export_service, identity_service,
                          organization_service)

router = APIRouter(tags=["pages"])
templates = Jinja2Templates(directory=str(Path(__file__).resolve().parent.parent / "auth" / "templates"))


templates.env.globals["console_url"] = lambda: get_settings().console_base_url


def _render(request: Request, name: str, context: dict[str, Any] | None = None):
    """Render a hosted page. Starlette 1.x takes (request, name, context)."""
    return templates.TemplateResponse(request, name, context or {})

# Google OIDC
from authlib.integrations.starlette_client import OAuth

oauth = OAuth()
_settings = get_settings()
oauth.register(
    name="google",
    client_id=_settings.google_client_id,
    client_secret=_settings.google_client_secret,
    server_metadata_url="https://accounts.google.com/.well-known/openid-configuration",
    client_kwargs={"scope": "openid email profile"},
)


def _error_text(exc: Exception) -> str:
    """The user-facing message for an error raised while handling a form."""
    return getattr(exc, "message", None) or "Something went wrong. Try again."


def _sign_in_form(request: Request, platform_db: Session, target: str, error: str | None = None, email: str | None = None):
    """Render the sign-in form; it carries the captcha widget when CAPTCHA_ENABLED."""
    settings = get_settings()
    return _render(request, "login.html", {
        "next": target, "error": error, "email": email, "google": bool(settings.google_client_id),
        "captcha_site_key": settings.turnstile_site_key if settings.captcha_enabled else "",
        "brand": branding_service.brand_for_next(platform_db, target),
    })


def _refused(page, exc: Exception):
    """Mark a re-rendered form as 429 with ``Retry-After`` when the sign-in limit refused it."""
    if isinstance(exc, VhealthError) and exc.status_code == 429:
        page.status_code = 429
        page.headers.update(exc.headers)
    return page


@router.get("/account/login", response_class=HTMLResponse)
def login_page(
    request: Request, next: str | None = None, error: str | None = None,
    platform_db: Session = Depends(get_platform_db),
):
    """Show the sign-in form (or skip to ``next`` when already signed in)."""
    target = safe_next(next)
    if session_user(request, platform_db) is not None:
        return RedirectResponse(url=target, status_code=303)
    return _sign_in_form(request, platform_db, target, error)


@router.post("/account/login")
async def login_submit(
    request: Request,
    email: str = Form(...),
    password: str = Form(...),
    mfa_code: str = Form(None),
    next: str = Form(None),
    captcha_token: str = Form(None, alias="cf-turnstile-response"),
    platform_db: Session = Depends(get_platform_db),
):
    """Check the sign-in form, set the session cookie and continue to ``next`` (only same-site paths)."""
    target = safe_next(next)
    try:
        ip = get_client_ip(request)
        check_login_rate(ip, email)
        await verify_turnstile(captcha_token, ip)
        _user, access_token, _raw_refresh = identity_service.login_user(platform_db, email, password, mfa_code or None)
    except Exception as exc:
        return _refused(_sign_in_form(request, platform_db, target, _error_text(exc), email), exc)
    response = RedirectResponse(url=target, status_code=303)
    set_session_cookie(response, access_token)
    return response


@router.get("/account/signup", response_class=HTMLResponse)
def signup_page(request: Request, next: str | None = None, platform_db: Session = Depends(get_platform_db)):
    """Show the signup form (branded when it continues to a white-labelled app)."""
    target = safe_next(next)
    return _render(request, "signup.html", {"next": target, "brand": branding_service.brand_for_next(platform_db, target)})


@router.post("/account/signup")
async def signup_submit(
    request: Request,
    email: str = Form(...),
    full_name: str = Form(...),
    password: str = Form(...),
    next: str = Form(None),
    platform_db: Session = Depends(get_platform_db),
):
    """Create the account from the signup form, sign in and continue."""
    target = safe_next(next)
    try:
        payload = SignupRequest(email=email, full_name=full_name, password=password)
        identity_service.signup_user(platform_db, payload)
    except Exception as exc:
        return _render(request, "signup.html", {"error": _error_text(exc), "next": target,
                                                "brand": branding_service.brand_for_next(platform_db, target)})
    return _render(
        request,
        "verify_email.html",
        {"success": False, "continue_url": f"/account/login?next={quote(target, safe='')}"},
    )


@router.get("/account/settings")
def account_settings_redirect():
    """Old URL: redirect to /account."""
    return RedirectResponse(url="/account", status_code=303)


def _account_context(request: Request, platform_db: Session, user: User, **extra: Any) -> dict[str, Any]:
    """Everything the account page shows: profile, tokens, connected apps and CSRF tokens."""
    from app.models.oauth import AppAuthorization, DeveloperApp

    grants = (
        platform_db.query(AppAuthorization, DeveloperApp)
        .join(DeveloperApp, DeveloperApp.id == AppAuthorization.app_id)
        .filter(AppAuthorization.user_id == user.id, AppAuthorization.revoked_at.is_(None))
        .order_by(AppAuthorization.id.desc())
        .all()
    )
    return {
        "user": user,
        "apps": [{"id": a.id, "app_id": app.id, "name": app.name, "scopes": a.scopes_json or [],
                  "granted": a.granted_at} for a, app in grants],
        "tokens": [t for t in auth_service.list_pats(platform_db, user.id) if t.revoked_at is None],
        "token_scopes": PAT_SCOPE_CHOICES,
        "has_password": bool(user.password_hash),
        "csrf": make_csrf_token(user, "account"),
        **extra,
    }


# Scopes offered when creating a personal access token from the account page.
PAT_SCOPE_CHOICES = [
    ("mcp", "MCP access for your own AI agent"),
    ("meals:read", "Read meals"), ("meals:write", "Log meals"),
    ("exercises:read", "Read exercises"), ("exercises:write", "Log exercises"),
    ("metrics:read", "Read body metrics"), ("metrics:write", "Log body metrics"),
    ("habits:read", "Read habits"), ("habits:write", "Log habits"),
    ("dashboard:read", "Read dashboard"), ("profile:read", "Read profile"),
]


def _csrf_problem(request: Request, csrf: str | None, user: User):
    """None when the form's CSRF token is valid, else a page explaining what to do."""
    try:
        check_csrf_token(csrf, user, "account")
    except VhealthError as exc:
        return _render(request, "message.html", {
            "title": "Please try again", "message": exc.message, "link_url": "/account", "link_text": "Back to your account",
        })
    return None


def _require_session(request: Request, platform_db: Session, next_path: str = "/account"):
    """The signed-in user from the session cookie, or a redirect to sign-in that returns here."""
    user = session_user(request, platform_db)
    if user is None:
        return None, RedirectResponse(url=f"/account/login?next={quote(next_path, safe='')}", status_code=303)
    return user, None


@router.get("/account", response_class=HTMLResponse)
def account_page(request: Request, platform_db: Session = Depends(get_platform_db)):
    """The account page: profile, personal access tokens and connected apps."""
    user, redirect = _require_session(request, platform_db)
    if redirect:
        return redirect
    return _render(request, "account.html", _account_context(request, platform_db, user))


@router.post("/account/tokens", response_class=HTMLResponse)
def account_create_token(
    request: Request,
    name: str = Form(...),
    scopes: list[str] = Form(default=[]),
    expires_in_days: int = Form(90),
    csrf: str = Form(None),
    platform_db: Session = Depends(get_platform_db),
):
    """Create a personal access token from the account page and show it once."""
    user, redirect = _require_session(request, platform_db)
    if redirect:
        return redirect
    if (problem := _csrf_problem(request, csrf, user)) is not None:
        return problem
    allowed = {code for code, _ in PAT_SCOPE_CHOICES}
    chosen = [sc for sc in scopes if sc in allowed]
    if not chosen:
        return _render(request, "account.html", _account_context(
            request, platform_db, user, error="Choose at least one permission for the token."))
    created = auth_service.create_pat(
        platform_db, user, PatCreateRequest(name=name, scopes=chosen, expires_in_days=max(1, min(expires_in_days, 3650)))
    )
    audit_service.record(platform_db, "user", user.id, "pat_created", target_type="pat",
                         target_id=created.id, after={"scopes": created.scopes})
    return _render(request, "account.html", _account_context(request, platform_db, user, new_token=created))


@router.post("/account/tokens/{token_id}/revoke")
def account_revoke_token(
    request: Request, token_id: int, csrf: str = Form(None), platform_db: Session = Depends(get_platform_db),
):
    """Revoke a personal access token from the account page."""
    user, redirect = _require_session(request, platform_db)
    if redirect:
        return redirect
    if (problem := _csrf_problem(request, csrf, user)) is not None:
        return problem
    auth_service.revoke_pat(platform_db, user.id, token_id)
    audit_service.record(platform_db, "user", user.id, "pat_revoked", target_type="pat", target_id=token_id)
    return RedirectResponse(url="/account", status_code=303)


@router.post("/account/apps/{authorization_id}/revoke")
def account_revoke_app(
    request: Request, authorization_id: int, csrf: str = Form(None), platform_db: Session = Depends(get_platform_db),
):
    """Revoke an app's access from the account page."""
    from app.models.oauth import AppAuthorization

    user, redirect = _require_session(request, platform_db)
    if redirect:
        return redirect
    if (problem := _csrf_problem(request, csrf, user)) is not None:
        return problem
    grant = platform_db.query(AppAuthorization).filter(
        AppAuthorization.id == authorization_id, AppAuthorization.user_id == user.id
    ).first()
    if grant is not None:
        organization_service.revoke_app_authorization(platform_db, grant.app_id, user.id)
        from app.models.oauth import DeveloperApp
        app = platform_db.query(DeveloperApp).filter(DeveloperApp.id == grant.app_id).first()
        audit_service.record(platform_db, "user", user.id, "app_authorization_revoked", target_type="app",
                             target_id=grant.app_id, org_id=app.org_id if app else None, after={"user_id": user.id})
    return RedirectResponse(url="/account", status_code=303)


def _support_context(platform_db: Session, user: User, **extra: Any) -> dict[str, Any]:
    """The help page: the user's requests to apps' organizations and the apps they can write to (connected ones)."""
    from app.models.oauth import AppAuthorization, DeveloperApp
    from app.models.organization import Organization
    from app.services import support_service

    connected = (
        platform_db.query(DeveloperApp, Organization.name)
        .join(AppAuthorization, AppAuthorization.app_id == DeveloperApp.id)
        .join(Organization, Organization.id == DeveloperApp.org_id)
        .filter(AppAuthorization.user_id == user.id, AppAuthorization.revoked_at.is_(None), DeveloperApp.status == "active")
        .order_by(DeveloperApp.name)
        .all()
    )
    return {
        "user": user,
        "tickets": support_service.requester_tickets(platform_db, user.id),
        "apps": [{"id": app.id, "name": app.name, "org_name": org_name} for app, org_name in connected],
        "csrf": make_csrf_token(user, "account"),
        **extra,
    }


@router.get("/account/support", response_class=HTMLResponse)
def account_support_page(request: Request, app: int | None = None, platform_db: Session = Depends(get_platform_db)):
    """Help with an app: the user's requests and a form to write to the company behind a connected app."""
    user, redirect = _require_session(request, platform_db, "/account/support")
    if redirect:
        return redirect
    return _render(request, "support.html", _support_context(platform_db, user, selected_app=app))


@router.post("/account/support", response_class=HTMLResponse)
def account_support_submit(
    request: Request,
    app_id: int = Form(...),
    subject: str = Form(""),
    body: str = Form(""),
    csrf: str = Form(None),
    platform_db: Session = Depends(get_platform_db),
):
    """Send a request to the organization behind one of the user's connected apps."""
    from app.models.oauth import DeveloperApp
    from app.services import support_service

    user, redirect = _require_session(request, platform_db, "/account/support")
    if redirect:
        return redirect
    if (problem := _csrf_problem(request, csrf, user)) is not None:
        return problem
    context = _support_context(platform_db, user, selected_app=app_id, subject=subject, body=body)
    if app_id not in {a["id"] for a in context["apps"]}:
        return _render(request, "support.html", {**context, "error": "Choose one of your connected apps."})
    if not subject.strip() or not body.strip() or len(subject) > 300 or len(body) > 20000:
        return _render(request, "support.html", {**context, "error": "Write a subject (up to 300 characters) and a message."})
    try:
        ticket = support_service.open_app_ticket(
            platform_db, user, platform_db.get(DeveloperApp, app_id), subject, body.strip(), "account")
    except VhealthError as exc:
        return _render(request, "support.html", {**context, "error": exc.message})
    return RedirectResponse(url=f"/account/support/{ticket.public_id}", status_code=303)


@router.get("/account/support/{public_id}", response_class=HTMLResponse)
def account_ticket_page(request: Request, public_id: str, platform_db: Session = Depends(get_platform_db)):
    """One of the user's requests: the conversation (no internal notes) and a reply box."""
    from app.services import support_service

    user, redirect = _require_session(request, platform_db, f"/account/support/{public_id}")
    if redirect:
        return redirect
    ticket = support_service.requester_ticket(platform_db, user.id, public_id)
    return _render(request, "support_ticket.html", {
        "ticket": support_service.ticket_out(platform_db, ticket, "requester"), "csrf": make_csrf_token(user, "account")})


@router.post("/account/support/{public_id}")
def account_ticket_reply(
    request: Request, public_id: str, body: str = Form(""), csrf: str = Form(None),
    platform_db: Session = Depends(get_platform_db),
):
    """Reply on one of the user's requests."""
    from app.services import support_service

    user, redirect = _require_session(request, platform_db, f"/account/support/{public_id}")
    if redirect:
        return redirect
    if (problem := _csrf_problem(request, csrf, user)) is not None:
        return problem
    ticket = support_service.requester_ticket(platform_db, user.id, public_id)
    if body.strip() and len(body) <= 20000:
        support_service.reply(platform_db, ticket, "customer", user, body.strip())
    return RedirectResponse(url=f"/account/support/{public_id}", status_code=303)


@router.post("/account/disable")
def account_disable(
    request: Request, password: str = Form(""), csrf: str = Form(None), platform_db: Session = Depends(get_platform_db),
):
    """Disable the account from the account page (password confirmed). Accounts aren't deleted:
    an admin turns it back on if the person asks."""
    user, redirect = _require_session(request, platform_db)
    if redirect:
        return redirect
    if (problem := _csrf_problem(request, csrf, user)) is not None:
        return problem
    try:
        export_service.disable_account(platform_db, user, password)
    except VhealthError:
        return _render(request, "account.html", _account_context(
            request, platform_db, user, error="That password isn't right, so your account is still on."))
    audit_service.record(platform_db, "user", user.id, "account_disabled", target_type="user", target_id=user.id)
    response = _render(request, "message.html", {
        "title": "Your account is disabled",
        "message": f"Your data is kept and nobody can sign in. To use it again, email {get_settings().support_email}.",
        "link_url": "/account/login", "link_text": "Back to sign-in"})
    clear_session_cookie(response)
    return response


@router.post("/account/logout")
def account_logout(request: Request, csrf: str = Form(None), platform_db: Session = Depends(get_platform_db)):
    """Sign out of the hosted pages (clears the session)."""
    user = session_user(request, platform_db)
    if user is not None and (problem := _csrf_problem(request, csrf, user)) is not None:
        return problem
    response = RedirectResponse(url="/account/login", status_code=303)
    clear_session_cookie(response)
    return response


@router.get("/account/verify-email", response_class=HTMLResponse)
def verify_email_page(request: Request, token: str = None, platform_db: Session = Depends(get_platform_db)):
    """Open a verification link: verify the email and show the result."""
    if token:
        try:
            identity_service.verify_email(platform_db, token)
            return _render(request, "verify_email.html", {"success": True})
        except Exception as exc:
            return _render(request, "verify_email.html", {"error": str(exc)})
    return _render(request, "verify_email.html", {})


@router.get("/account/forgot-password", response_class=HTMLResponse)
def forgot_password_page(request: Request):
    """Show the forgot-password form."""
    return _render(request, "forgot_password.html", {})


@router.post("/account/forgot-password")
async def forgot_password_submit(
    request: Request,
    email: str = Form(...),
    platform_db: Session = Depends(get_platform_db),
):
    """Send the reset email if the account exists (same message either way)."""
    identity_service.forgot_password(platform_db, email)
    return _render(
        request,
        "forgot_password.html",
        {"message": "If the email exists, a reset link has been sent."},
    )


@router.get("/account/reset-password", response_class=HTMLResponse)
def reset_password_page(request: Request, token: str = None):
    """Show the new-password form for a reset link."""
    return _render(request, "reset_password.html", {"token": token})


@router.post("/account/reset-password")
async def reset_password_submit(
    request: Request,
    token: str = Form(...),
    new_password: str = Form(...),
    platform_db: Session = Depends(get_platform_db),
):
    """Set the new password from a reset link."""
    try:
        identity_service.reset_password(platform_db, token, new_password)
        return _render(request, "reset_password.html", {"success": True})
    except Exception as exc:
        return _render(request, "reset_password.html", {"token": token, "error": str(exc)})


# Google OIDC
@router.get("/account/google/login")
async def google_login(request: Request):
    """Start Google sign-in (OAuth redirect to Google)."""
    if not get_settings().google_client_id:
        return RedirectResponse(url="/account/login", status_code=303)
    request.session["next"] = safe_next(request.query_params.get("next"))
    redirect_uri = get_settings().account_base_url + "/account/google/callback"
    return await oauth.google.authorize_redirect(request, redirect_uri)


@router.get("/account/google/callback")
async def google_callback(request: Request, platform_db: Session = Depends(get_platform_db)):
    """Finish Google sign-in: link or create the account, then sign in or ask for the MFA code when enabled."""
    try:
        token = await oauth.google.authorize_access_token(request)
        userinfo = token.get("userinfo", {})
        email = userinfo.get("email", "")
        name = userinfo.get("name", email.split("@")[0] if email else "User")
        if not email:
            return RedirectResponse(url="/account/login?error=no_email", status_code=303)

        user = platform_db.query(User).filter(User.email == email.strip().lower()).first()
        if user is None:
            now = datetime.datetime.now(datetime.timezone.utc)
            user = User(
                email=email.strip().lower(),
                password_hash=None,
                full_name=name,
                plan_tier="free",
                email_verified_at=now,
                status="active",
            )
            platform_db.add(user)
            platform_db.flush()
            mk = now.strftime("%Y-%m")
            platform_db.add(UserStorageSettings(user_id=user.id, storage_mode="platform"))
            platform_db.add(UsageMeter(user_id=user.id, mcp_calls_month_key=mk, llm_parses_month_key=mk))
            platform_db.add(UserNutritionProfile(user_id=user.id, allergies_json=[]))
            platform_db.commit()

        elif user.email_verified_at is None:
            # Google proved who owns this address. Whoever registered it with a password
            # without verifying must not keep access (pre-account takeover).
            user.email_verified_at = datetime.datetime.now(datetime.timezone.utc)
            user.password_hash = None
            platform_db.query(identity_service.MfaCredential).filter_by(user_id=user.id).delete()
            platform_db.commit()
            auth_service.revoke_all_sessions(platform_db, user.id, include_pats=True)

        if not user.is_active:
            try:
                identity_service.require_active(user)
            except VhealthError as exc:
                return RedirectResponse(url=f"/account/login?error={quote(exc.message)}", status_code=303)
        identity_service.link_oauth_account(platform_db, user, "google", userinfo.get("sub", ""), email)

        if identity_service.confirmed_mfa(platform_db, user) is not None:
            request.session["mfa_user_id"] = user.id
            return RedirectResponse(url="/account/two-step", status_code=303)
        access_token, raw_refresh = identity_service._issue_session(platform_db, user)
        response = RedirectResponse(url=safe_next(request.session.pop("next", None)), status_code=303)
        set_session_cookie(response, access_token)
        return response
    except Exception:
        return RedirectResponse(url="/account/login?error=Google+sign-in+failed", status_code=303)


def _pending_mfa_user(request: Request, platform_db: Session) -> User | None:
    """The user Google signed in who still owes an MFA code (kept in the signed ``vh_flow`` cookie)."""
    user_id = request.session.get("mfa_user_id")
    return platform_db.query(User).filter(User.id == user_id).first() if user_id else None


@router.get("/account/two-step", response_class=HTMLResponse)
def two_step_page(request: Request, platform_db: Session = Depends(get_platform_db)):
    """Ask for the MFA code after Google sign-in."""
    if _pending_mfa_user(request, platform_db) is None:
        return RedirectResponse(url="/account/login", status_code=303)
    return _render(request, "two_step.html")


@router.post("/account/two-step")
def two_step_submit(
    request: Request, mfa_code: str = Form(""), platform_db: Session = Depends(get_platform_db),
):
    """Check the MFA code after Google sign-in, set the session cookie and continue."""
    user = _pending_mfa_user(request, platform_db)
    if user is None:
        return RedirectResponse(url="/account/login", status_code=303)
    try:
        check_login_rate(get_client_ip(request), user.email)
        identity_service.require_active(user)
        identity_service.check_mfa(platform_db, user, mfa_code)
    except VhealthError as exc:
        return _refused(_render(request, "two_step.html", {"error": exc.message}), exc)
    access_token, _raw_refresh = identity_service._issue_session(platform_db, user)
    request.session.pop("mfa_user_id")
    response = RedirectResponse(url=safe_next(request.session.pop("next", None)), status_code=303)
    set_session_cookie(response, access_token)
    return response
