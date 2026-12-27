"""Hosted account API (/api/v1/account): signup, email verification, sign-in with MFA, password reset and sessions."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Request, status
from sqlalchemy.orm import Session

from app.api.deps import get_auth_context, get_client_ip, get_platform_db
from app.core.config import get_settings
from app.core.rate_limit import rate_limiter
from app.core.security import verify_turnstile
from app.schemas.identity import (
    ForgotPasswordRequest,
    LoginRequest,
    MfaVerifyRequest,
    ResetPasswordRequest,
    SignupRequest,
    VerifyEmailRequest,
)

from app.services import identity_service

router = APIRouter(prefix="/account", tags=["identity"])


@router.post("/signup", status_code=status.HTTP_201_CREATED)
async def signup(
    payload: SignupRequest,
    request: Request,
    platform_db: Session = Depends(get_platform_db),
):
    """Create an account and email a verification link (captcha when enabled; rate limited)."""
    settings = get_settings()
    ip = get_client_ip(request)
    rate_limiter.check(f"reg:{ip}", settings.rl_register_limit, settings.rl_register_window_seconds)
    await verify_turnstile(payload.captcha_token, ip)
    user = identity_service.signup_user(platform_db, payload)
    return {
        "id": user.id,
        "email": user.email,
        "email_verified": user.email_verified_at is not None,
    }


@router.post("/resend-verification", status_code=status.HTTP_202_ACCEPTED)
def resend_verification(
    request: Request,
    ctx=Depends(get_auth_context),
    platform_db: Session = Depends(get_platform_db),
):
    """Send the verification email again (rate limited)."""
    rate_limiter.check(f"resend-verify:{ctx.user.id}", 5, 3600)
    identity_service.resend_verification_email(platform_db, ctx.user)
    return {"detail": "Verification email sent."}


@router.post("/verify-email")
def verify_email(
    payload: VerifyEmailRequest,
    platform_db: Session = Depends(get_platform_db),
):
    """Verify the email with a link token."""
    user = identity_service.verify_email(platform_db, payload.token)
    return {"email": user.email, "verified": True}


@router.post("/login")
async def login(
    payload: LoginRequest,
    request: Request,
    platform_db: Session = Depends(get_platform_db),
):
    """Sign in; returns tokens and sets the session cookie for the hosted pages."""
    settings = get_settings()
    ip = get_client_ip(request)
    rate_limiter.check(f"login:{ip}", settings.rl_login_limit, settings.rl_login_window_seconds)
    await verify_turnstile(payload.captcha_token, ip)
    user, access_token, raw_refresh = identity_service.login_user(
        platform_db, payload.email, payload.password, payload.mfa_code
    )
    mfa = platform_db.query(identity_service.MfaCredential).filter(
        identity_service.MfaCredential.user_id == user.id,
        identity_service.MfaCredential.confirmed_at.isnot(None),
    ).first()
    return {
        "user": {
            "id": user.id,
            "email": user.email,
            "full_name": user.full_name,
            "email_verified": user.email_verified_at is not None,
            "mfa_enabled": mfa is not None,
        },
        "access_token": access_token,
        "refresh_token": raw_refresh,
        "token_type": "bearer",
        "expires_in": settings.jwt_access_token_expire_seconds,
    }


@router.post("/forgot-password")
async def forgot_password(
    payload: ForgotPasswordRequest,
    request: Request,
    platform_db: Session = Depends(get_platform_db),
):
    """Email a reset link if the account exists (same answer either way)."""
    settings = get_settings()
    ip = get_client_ip(request)
    rate_limiter.check(f"forgot:{ip}", settings.rl_login_limit, settings.rl_login_window_seconds)
    await verify_turnstile(payload.captcha_token, ip)
    identity_service.forgot_password(platform_db, payload.email)
    return {"detail": "If the email exists, a reset link has been sent."}


@router.post("/reset-password")
def reset_password(
    payload: ResetPasswordRequest,
    platform_db: Session = Depends(get_platform_db),
):
    """Set a new password from a reset token."""
    user = identity_service.reset_password(platform_db, payload.token, payload.new_password)
    return {"email": user.email, "detail": "Password has been reset."}


@router.post("/mfa/enroll")
def mfa_enroll(
    platform_db: Session = Depends(get_platform_db),
    ctx=Depends(get_auth_context),
):
    """Start authenticator setup; returns the secret, QR URI and recovery codes."""
    secret, qr_uri, recovery_codes = identity_service.enroll_mfa(platform_db, ctx.user)
    return {"secret": secret, "qr_uri": qr_uri, "recovery_codes": recovery_codes}


@router.post("/mfa/confirm")
def mfa_confirm(
    payload: MfaVerifyRequest,
    platform_db: Session = Depends(get_platform_db),
    ctx=Depends(get_auth_context),
):
    """Turn MFA on with a code from the authenticator."""
    identity_service.confirm_mfa(platform_db, ctx.user, payload.code)
    return {"detail": "MFA enabled."}


@router.get("/sessions")
def list_sessions(
    platform_db: Session = Depends(get_platform_db),
    ctx=Depends(get_auth_context),
):
    """The caller's signed-in sessions."""
    sessions = platform_db.query(identity_service.UserSession).filter(
        identity_service.UserSession.user_id == ctx.user.id
    ).order_by(identity_service.UserSession.created_at.desc()).all()
    return [
        {
            "id": s.id,
            "user_agent": s.user_agent,
            "ip": s.ip,
            "created_at": s.created_at,
            "last_used_at": s.last_used_at,
            "expires_at": s.expires_at,
            "revoked": s.revoked_at is not None,
        }
        for s in sessions
    ]


@router.delete("/sessions/{session_id}", status_code=204)
def revoke_session(
    session_id: int,
    platform_db: Session = Depends(get_platform_db),
    ctx=Depends(get_auth_context),
):
    """Sign out one session."""
    identity_service.revoke_session(platform_db, ctx.user.id, session_id)
    return None


@router.post("/sessions/revoke-all", status_code=204)
def revoke_all_sessions(
    platform_db: Session = Depends(get_platform_db),
    ctx=Depends(get_auth_context),
):
    """Sign out every session."""
    identity_service.revoke_all_sessions(platform_db, ctx.user.id)
    return None