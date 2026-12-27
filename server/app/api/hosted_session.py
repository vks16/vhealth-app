"""Session cookie, safe redirects and CSRF tokens for the hosted pages on the API host.

The hosted sign-in sets a cookie holding a first-party access token. The OAuth
authorize/consent flow and the /account page read it; every state-changing form
carries a signed CSRF token bound to the signed-in user.
"""
from __future__ import annotations

from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer
from fastapi import Request, Response
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.errors import VhealthError
from app.core.security import decode_access_token
from app.models.platform import User

CSRF_MAX_AGE_SECONDS = 60 * 30


def session_cookie_name() -> str:
    """The session cookie's name (``__Host-`` prefixed when cookies are secure)."""
    # The __Host- prefix is only valid on Secure cookies (local http runs turn Secure off).
    return "__Host-vh_session" if get_settings().session_cookie_secure else "vh_session"


def set_session_cookie(response: Response, access_token: str) -> None:
    """Set the HttpOnly session cookie holding the access token."""
    settings = get_settings()
    response.set_cookie(
        key=session_cookie_name(),
        value=access_token,
        max_age=settings.jwt_access_token_expire_seconds,
        httponly=True,
        secure=settings.session_cookie_secure,
        samesite=settings.session_cookie_samesite,
        path="/",
    )


def clear_session_cookie(response: Response) -> None:
    """Remove the session cookie."""
    settings = get_settings()
    response.delete_cookie(
        key=session_cookie_name(), path="/",
        secure=settings.session_cookie_secure, httponly=True, samesite=settings.session_cookie_samesite,
    )


def session_user(request: Request, platform_db: Session) -> User | None:
    """The signed-in user from the hosted session cookie, or None."""
    token = request.cookies.get(session_cookie_name())
    if not token:
        return None
    try:
        payload = decode_access_token(token)
        user_id = int(payload["sub"])
    except (VhealthError, KeyError, TypeError, ValueError):
        return None
    if payload.get("client_id"):  # app tokens never act as a hosted session
        return None
    user = platform_db.query(User).filter(User.id == user_id).first()
    if user is None or not user.is_active:
        return None
    return user


def safe_next(target: str | None, default: str = "/account") -> str:
    """Only same-site paths; never another host (open redirect)."""
    if target and target.startswith("/") and not target.startswith("//") and "\\" not in target:
        return target
    return default


def _serializer(purpose: str) -> URLSafeTimedSerializer:
    """A signer for CSRF tokens for one purpose (e.g. "logout")."""
    return URLSafeTimedSerializer(get_settings().jwt_secret, salt=f"vh-hosted-{purpose}")


def make_csrf_token(user: User, purpose: str) -> str:
    """A CSRF token tying a form to this user and purpose."""
    return _serializer(purpose).dumps({"uid": user.id})


def check_csrf_token(token: str | None, user: User, purpose: str) -> None:
    """Refuse (403) a form whose CSRF token isn't valid for this user and purpose."""
    try:
        data = _serializer(purpose).loads(token or "", max_age=CSRF_MAX_AGE_SECONDS)
    except (BadSignature, SignatureExpired) as exc:
        raise VhealthError(403, "csrf_failed", "This form expired. Go back and try again.") from exc
    if data.get("uid") != user.id:
        raise VhealthError(403, "csrf_failed", "This form belongs to a different session.")
