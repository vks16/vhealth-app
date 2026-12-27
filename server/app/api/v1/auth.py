"""Token API for apps and scripts (/api/v1/auth): register, login, refresh, logout, current user and personal access tokens."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Request, Response, status
from sqlalchemy.orm import Session

from app.api.deps import AuthContext, get_auth_context, get_client_ip, get_platform_db, require_scope
from app.core.config import get_settings
from app.core.rate_limit import rate_limiter
from app.core.security import verify_turnstile
from app.schemas.auth import (
    AuthTokenResponse,
    ChangePasswordRequest,
    LoginRequest,
    LogoutAllRequest,
    LogoutRequest,
    PatCreateRequest,
    PatCreateResponse,
    PatOut,
    RefreshRequest,
    RegisterRequest,
    UserMePatch,
    UserOut,
)
from app.services import audit_service, auth_service

router = APIRouter(prefix="/auth", tags=["auth"])


@router.post("/register", response_model=AuthTokenResponse, status_code=status.HTTP_201_CREATED)
async def register(
    payload: RegisterRequest,
    request: Request,
    platform_db: Session = Depends(get_platform_db),
) -> AuthTokenResponse:
    """Create an account and sign in (legacy; new accounts use /account/signup)."""
    settings = get_settings()
    ip = get_client_ip(request)
    rate_limiter.check(f"reg:{ip}", settings.rl_register_limit, settings.rl_register_window_seconds)
    await verify_turnstile(payload.captcha_token, ip)
    return auth_service.register_user(platform_db, payload)


@router.post("/login", response_model=AuthTokenResponse)
async def login(
    payload: LoginRequest,
    request: Request,
    platform_db: Session = Depends(get_platform_db),
) -> AuthTokenResponse:
    """Sign in with email and password; returns an access token and a rotating refresh token."""
    settings = get_settings()
    ip = get_client_ip(request)
    rate_limiter.check(f"login:{ip}", settings.rl_login_limit, settings.rl_login_window_seconds)
    await verify_turnstile(payload.captcha_token, ip)
    return auth_service.login_user(platform_db, payload)


@router.post("/refresh", response_model=AuthTokenResponse)
def refresh(
    payload: RefreshRequest,
    request: Request,
    platform_db: Session = Depends(get_platform_db),
) -> AuthTokenResponse:
    """Swap a refresh token for new tokens."""
    settings = get_settings()
    ip = get_client_ip(request)
    rate_limiter.check(f"refresh:{ip}", settings.rl_refresh_limit, settings.rl_refresh_window_seconds)
    return auth_service.rotate_refresh_token(platform_db, payload.refresh_token)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(
    payload: LogoutRequest,
    ctx: AuthContext = Depends(get_auth_context),
    platform_db: Session = Depends(get_platform_db),
) -> Response:
    """Sign out the session behind a refresh token."""
    auth_service.revoke_refresh_token(platform_db, ctx.user.id, payload.refresh_token)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/logout-all", status_code=status.HTTP_204_NO_CONTENT)
def logout_all(
    payload: LogoutAllRequest = LogoutAllRequest(),
    ctx: AuthContext = Depends(get_auth_context),
    platform_db: Session = Depends(get_platform_db),
) -> Response:
    """Sign out every session (optionally revoke personal access tokens)."""
    auth_service.revoke_all_sessions(platform_db, ctx.user.id, include_pats=payload.include_pats)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/change-password", status_code=status.HTTP_204_NO_CONTENT)
def change_password(
    payload: ChangePasswordRequest,
    ctx: AuthContext = Depends(get_auth_context),
    platform_db: Session = Depends(get_platform_db),
) -> Response:
    """Change the password."""
    auth_service.change_password(platform_db, ctx.user, payload)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/me", response_model=UserOut)
def get_me(ctx: AuthContext = Depends(require_scope("profile:read"))) -> UserOut:
    """The signed-in user."""
    return auth_service.build_user_out(ctx.user, storage_mode=ctx.storage_mode)


@router.patch("/me", response_model=UserOut)
def patch_me(
    payload: UserMePatch,
    ctx: AuthContext = Depends(require_scope("profile:write")),
    platform_db: Session = Depends(get_platform_db),
) -> UserOut:
    """Edit the signed-in user's name, timezone or units."""
    return auth_service.update_me(platform_db, ctx.user, payload, storage_mode=ctx.storage_mode)


@router.post("/tokens", response_model=PatCreateResponse, status_code=status.HTTP_201_CREATED)
def create_token(
    payload: PatCreateRequest,
    ctx: AuthContext = Depends(get_auth_context),
    platform_db: Session = Depends(get_platform_db),
) -> PatCreateResponse:
    """Create a personal access token (shown once)."""
    created = auth_service.create_pat(platform_db, ctx.user, payload)
    audit_service.record(platform_db, "user", ctx.user.id, "pat_created", target_type="pat",
                         target_id=created.id, after={"scopes": created.scopes})
    return created


@router.get("/tokens", response_model=list[PatOut])
def list_tokens(
    ctx: AuthContext = Depends(get_auth_context),
    platform_db: Session = Depends(get_platform_db),
) -> list[PatOut]:
    """The caller's personal access tokens."""
    return auth_service.list_pats(platform_db, ctx.user.id)


@router.delete("/tokens/{token_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_token(
    token_id: int,
    ctx: AuthContext = Depends(get_auth_context),
    platform_db: Session = Depends(get_platform_db),
) -> Response:
    """Revoke a personal access token."""
    auth_service.revoke_pat(platform_db, ctx.user.id, token_id)
    audit_service.record(platform_db, "user", ctx.user.id, "pat_revoked", target_type="pat", target_id=token_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
