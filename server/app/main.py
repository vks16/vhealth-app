"""Builds the FastAPI application: middleware, error handlers, routers and health checks."""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager, suppress
import time

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from starlette.middleware.sessions import SessionMiddleware
from fastapi.responses import JSONResponse

from app.api.maintenance_gate import MaintenanceGateMiddleware
from app.api.pages import router as pages_router
from app.api.v1 import api_v1_router
from app.core.config import get_settings
from app.core.errors import (
    VhealthError,
    error_payload,
    http_exception_handler,
    unhandled_exception_handler,
    validation_error_handler,
    vhealth_error_handler,
)
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.api.deps import get_platform_db
from app.db.session import dispose_all_engines, get_platform_engine
from app.mcp.server import router as mcp_router
from app.services.ops_service import ops_scheduler_loop, telemetry


@asynccontextmanager
async def lifespan(_app: FastAPI):
    """Start-up and shut-down: open the database engine and, when enabled, run the ops scheduler in the background."""
    get_platform_engine()
    ops_task = None
    if get_settings().ops_scheduler_enabled:
        ops_task = asyncio.create_task(ops_scheduler_loop())
    try:
        yield
    finally:
        if ops_task is not None:
            ops_task.cancel()
            with suppress(asyncio.CancelledError):
                await ops_task
        dispose_all_engines()


def create_app() -> FastAPI:
    """Create the API application.

    Registers CORS, the maintenance gate, the security/body-size middleware, the error handlers that
    produce the standard ``{"error": {...}}`` envelope, every router under ``/api/v1``, the hosted
    account pages and ``/health`` + ``/ready``.
    """
    settings = get_settings()
    app = FastAPI(
        title="Vhealth Nutrition & Exercise API",
        version="0.1.0",
        description=(
            "Multi-user nutrition & exercise tracking backend with structured Free+ REST APIs, "
            "a choice of storage, Streamable HTTP MCP server (/mcp), and Premium AI endpoints."
        ),
        docs_url="/docs",
        openapi_url="/openapi.json",
        debug=settings.debug,
        lifespan=lifespan,
    )

    # Maintenance mode. Added first so it runs inside CORS: browsers can read its 503.
    app.add_middleware(MaintenanceGateMiddleware)
    # Signed cookie session: only the Google sign-in flow uses it (authlib state + next=).
    app.add_middleware(
        SessionMiddleware,
        secret_key=settings.jwt_secret,
        session_cookie="vh_flow",
        same_site="lax",
        https_only=settings.session_cookie_secure,
        max_age=600,
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "Idempotency-Key", "X-Admin-Api-Key", "X-CSRF-Token"],
    )

    @app.middleware("http")
    async def security_and_size_middleware(request: Request, call_next):
        """Reject bodies over MAX_BODY_BYTES (413), add security headers and record request timing for ops telemetry."""
        t0 = time.perf_counter()
        max_bytes = get_settings().max_body_bytes
        content_len = request.headers.get("content-length")
        if content_len and content_len.isdigit() and int(content_len) > max_bytes:
            telemetry.record(request.url.path, 413, (time.perf_counter() - t0) * 1000.0)
            return JSONResponse(
                status_code=413,
                content=error_payload("payload_too_large", "Request body exceeds maximum allowed size"),
            )
        body = await request.body()
        if len(body) > max_bytes:
            telemetry.record(request.url.path, 413, (time.perf_counter() - t0) * 1000.0)
            return JSONResponse(
                status_code=413,
                content=error_payload("payload_too_large", "Request body exceeds maximum allowed size"),
            )
        status_code = 500
        try:
            response = await call_next(request)
            status_code = response.status_code
        finally:
            telemetry.record(request.url.path, status_code, (time.perf_counter() - t0) * 1000.0)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        return response

    app.add_exception_handler(VhealthError, vhealth_error_handler)
    app.add_exception_handler(RequestValidationError, validation_error_handler)
    app.add_exception_handler(HTTPException, http_exception_handler)
    app.add_exception_handler(Exception, unhandled_exception_handler)

    @app.get("/health", tags=["health"])
    def health() -> dict[str, str]:
        """Liveness check: the process is up (no database access)."""
        return {"status": "ok"}

    @app.get("/ready", tags=["health"])
    def ready(platform_db: Session = Depends(get_platform_db)) -> dict[str, str]:
        """Readiness check: the platform database answers a trivial query."""
        platform_db.execute(text("SELECT 1"))
        return {"status": "ready"}

    app.include_router(api_v1_router, prefix=settings.api_v1_prefix)
    app.include_router(mcp_router)
    app.include_router(pages_router)
    return app


app = create_app()
