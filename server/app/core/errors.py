"""Errors and the standard error envelope ``{"error": {"code", "message", "details"}}``.

Raise :class:`VhealthError` anywhere; the handlers here turn it, validation errors, HTTP errors
and unexpected exceptions into that envelope.
"""
from __future__ import annotations

from typing import Any

from fastapi import HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse


class VhealthError(Exception):
    """Domain/application error serialized into the standard Vhealth error envelope."""

    def __init__(
        self,
        status_code: int,
        code: str,
        message: str,
        details: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        """An error with an HTTP status, a machine code and a message shown to the user.

        Args:
            status_code: HTTP status. code: stable snake_case code clients can branch on.
            message: plain sentence for people. details: extra data. headers: extra response headers.
        """
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.details = details or {}
        self.headers = headers or {}


def error_payload(code: str, message: str, details: dict[str, Any] | None = None) -> dict[str, Any]:
    """Build the standard error body."""
    return {"error": {"code": code, "message": message, "details": details or {}}}


async def vhealth_error_handler(_request: Request, exc: VhealthError) -> JSONResponse:
    """Render a VhealthError as the standard envelope with its status and headers."""
    return JSONResponse(
        status_code=exc.status_code,
        content=error_payload(exc.code, exc.message, exc.details),
        headers=exc.headers,
    )


async def validation_error_handler(_request: Request, exc: RequestValidationError) -> JSONResponse:
    """Render request validation errors (422) without echoing submitted values."""
    safe_errors = [
        {
            "loc": [str(part) for part in err.get("loc", ())],
            "msg": str(err.get("msg", "Invalid input")),
            "type": str(err.get("type", "value_error")),
        }
        for err in exc.errors()
    ]
    return JSONResponse(
        status_code=422,
        content=error_payload("validation_error", "Request validation failed", {"errors": safe_errors}),
    )


async def http_exception_handler(_request: Request, exc: HTTPException) -> JSONResponse:
    """Render Starlette/FastAPI HTTP exceptions (e.g. 401 from auth) as the standard envelope."""
    code = "unauthorized" if exc.status_code == 401 else "http_error"
    message = exc.detail if isinstance(exc.detail, str) else "Request failed"
    return JSONResponse(
        status_code=exc.status_code,
        content=error_payload(code, message, {}),
        headers=getattr(exc, "headers", None) or {},
    )


async def unhandled_exception_handler(_request: Request, _exc: Exception) -> JSONResponse:
    """Render any unexpected exception as a 500 without leaking internals."""
    return JSONResponse(
        status_code=500,
        content=error_payload("internal_error", "An unexpected server error occurred", {}),
    )
