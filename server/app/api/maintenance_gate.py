"""Maintenance gate: while maintenance mode is on, only admins reach the API.

Everyone else gets 503 `maintenance` (hosted /account pages get an HTML page). A few
routes always stay open so admins can sign in and nothing is lost meanwhile: health
checks, API docs, public endpoints (status, pricing), sign-in / refresh / sign-out,
GET /auth/me (the console reads `is_admin` from it), and payment webhooks.

Added inside CORSMiddleware so browsers can read the 503 body.
"""
from __future__ import annotations

from pathlib import Path

from fastapi.responses import JSONResponse
from fastapi.templating import Jinja2Templates
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.types import ASGIApp, Receive, Scope, Send

from app.core.config import get_settings
from app.core.errors import VhealthError, error_payload
from app.db.session import get_platform_session_factory
from app.models.platform import User
from app.services import maintenance_service

RETRY_AFTER_SECONDS = "300"
MESSAGE = "Vhealth is down for maintenance. Please try again later."

_templates = Jinja2Templates(directory=str(Path(__file__).resolve().parent.parent / "auth" / "templates"))

_OPEN_PATHS = {"/health", "/ready", "/docs", "/docs/oauth2-redirect", "/redoc", "/openapi.json"}


def _open_api_routes(prefix: str) -> set[tuple[str, str]]:
    """API routes that stay open during maintenance (sign-in, refresh, current user)."""
    return {
        ("POST", f"{prefix}/account/login"),
        ("POST", f"{prefix}/auth/login"),
        ("POST", f"{prefix}/auth/refresh"),
        ("POST", f"{prefix}/auth/logout"),
        ("GET", f"{prefix}/auth/me"),
    }


def is_always_open(method: str, path: str) -> bool:
    """Whether a request bypasses maintenance: health, docs, public pages, sign-in and payment webhooks."""
    prefix = get_settings().api_v1_prefix
    path = path.rstrip("/") or "/"
    if method == "OPTIONS" or path in _OPEN_PATHS or path.startswith(f"{prefix}/public/"):
        return True
    if method == "POST" and path.startswith(f"{prefix}/billing/webhooks/"):  # payments must still land
        return True
    return (method, path) in _open_api_routes(prefix)


def _request_user(request: Request) -> User | None:
    """The caller behind a bearer token (session, PAT, OAuth user token) or hosted cookie."""
    from app.api.deps import authenticate_bearer
    from app.api.hosted_session import session_user

    db = get_platform_session_factory()()
    try:
        scheme, _, token = request.headers.get("authorization", "").partition(" ")
        if scheme.lower() == "bearer" and token.strip():
            try:
                return authenticate_bearer(token.strip(), db).user
            except VhealthError:
                return None
        return session_user(request, db)
    finally:
        db.close()


def _blocked(request: Request, state: maintenance_service.MaintenanceState):
    """The 503 response for a blocked request: JSON for the API, an HTML page for browsers."""
    headers = {"Retry-After": RETRY_AFTER_SECONDS, "Cache-Control": "no-store"}
    if request.url.path.startswith("/account"):
        return _templates.TemplateResponse(
            request, "maintenance.html", {"note": state.note}, status_code=503, headers=headers
        )
    return JSONResponse(
        status_code=503,
        content=error_payload("maintenance", MESSAGE, {"note": state.note}),
        headers=headers,
    )


class MaintenanceGateMiddleware:
    """ASGI middleware that answers 503 to non-admins while maintenance mode is on."""
    def __init__(self, app: ASGIApp) -> None:
        """Wrap the app."""
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Let open routes and platform admins through; block everyone else while maintenance is on."""
        if scope["type"] != "http" or is_always_open(scope["method"], scope["path"]):
            await self.app(scope, receive, send)
            return
        state = maintenance_service.cached_state() or await run_in_threadpool(maintenance_service.current_state)
        if not state.enabled:
            await self.app(scope, receive, send)
            return
        request = Request(scope)
        user = await run_in_threadpool(_request_user, request)
        if maintenance_service.has_access(user):
            await self.app(scope, receive, send)
            return
        await _blocked(request, state)(scope, receive, send)
