"""Platform admin users API (/api/v1/platform/users): search, view, suspend, reactivate and sign out users."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.api.deps import get_platform_db, require_platform_role
from app.core.config import get_settings
from app.core.errors import VhealthError
from app.core.security import utcnow
from app.models.platform import User
from app.models.identity import UserSession, MfaCredential
from app.services import audit_service, email_service

router = APIRouter(prefix="/platform/users", tags=["platform-users"])


def _user_out(u: User) -> dict[str, Any]:
    """A user as the admin site sees them."""
    return {
        "id": u.id,
        "email": u.email,
        "full_name": u.full_name,
        "plan_tier": u.plan_tier,
        "is_admin": u.is_admin,
        "status": getattr(u, "status", "active"),
        "email_verified_at": u.email_verified_at.isoformat() if getattr(u, "email_verified_at", None) else None,
        "last_login_at": u.last_login_at.isoformat() if getattr(u, "last_login_at", None) else None,
        "created_at": u.created_at.isoformat() if u.created_at else None,
    }


@router.get("")
def list_users(
    q: str | None = Query(None, description="Search by email or name"),
    status: str | None = None,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    ctx=Depends(require_platform_role("platform_readonly")),
    platform_db: Session = Depends(get_platform_db),
):
    """Users, newest first, searchable by email or name."""
    query = platform_db.query(User)
    if status:
        query = query.filter(User.status == status)
    if q:
        query = query.filter(User.email.ilike(f"%{q}%") | User.full_name.ilike(f"%{q}%"))
    total = query.count()
    users = query.order_by(User.created_at.desc()).offset(offset).limit(limit).all()
    return {"items": [_user_out(u) for u in users], "total": total}


@router.get("/{user_id}")
def get_user(
    user_id: int,
    ctx=Depends(require_platform_role("platform_readonly")),
    platform_db: Session = Depends(get_platform_db),
):
    """One user with session count, MFA status and the organizations they belong to."""
    user = platform_db.query(User).filter(User.id == user_id).first()
    if user is None:
        raise VhealthError(404, "not_found", "User not found")
    sessions = platform_db.query(UserSession).filter(
        UserSession.user_id == user_id, UserSession.revoked_at.is_(None)
    ).count()
    mfa = platform_db.query(MfaCredential).filter(
        MfaCredential.user_id == user_id, MfaCredential.confirmed_at.isnot(None)
    ).first()
    from app.models.organization import Organization, OrganizationMember
    memberships = (platform_db.query(OrganizationMember, Organization.name)
                   .join(Organization, Organization.id == OrganizationMember.org_id)
                   .filter(OrganizationMember.user_id == user_id, OrganizationMember.status == "active")
                   .order_by(Organization.name).all())
    detail = _user_out(user)
    detail["active_sessions"] = sessions
    detail["mfa_enabled"] = mfa is not None
    detail["organizations"] = [{"id": m.org_id, "name": name, "role": m.role} for m, name in memberships]
    return detail


@router.post("/{user_id}/suspend")
def suspend_user(
    user_id: int,
    ctx=Depends(require_platform_role("platform_admin")),
    platform_db: Session = Depends(get_platform_db),
):
    """Suspend a user: they can't sign in and their sessions end (audited)."""
    user = platform_db.query(User).filter(User.id == user_id).first()
    if user is None:
        raise VhealthError(404, "not_found", "User not found")
    user.status = "suspended"
    user.is_active = False  # every token check reads is_active: existing sessions/PATs/app tokens stop now
    audit_service.record(platform_db, "user", ctx.user.id, "user_suspended",
                        target_type="user", target_id=user_id)
    platform_db.commit()
    return {"status": "suspended"}


@router.post("/{user_id}/reactivate")
def reactivate_user(
    user_id: int,
    ctx=Depends(require_platform_role("platform_admin")),
    platform_db: Session = Depends(get_platform_db),
):
    """Turn a suspended or disabled account back on (audited). Someone who disabled their own account asked us
    to, so they're emailed that they can sign in again."""
    user = platform_db.query(User).filter(User.id == user_id).first()
    if user is None:
        raise VhealthError(404, "not_found", "User not found")
    was = user.status
    user.status = "active"
    user.is_active = True
    audit_service.record(platform_db, "user", ctx.user.id, "user_reactivated",
                        target_type="user", target_id=user_id, before={"status": was})
    platform_db.commit()
    if was == "disabled":
        email_service.queue_email(
            platform_db, user.email, "Your Vhealth account is back on",
            f"Your account is on again. Sign in at {get_settings().account_base_url}/account/login.",
            template="account_reactivated")
    return {"status": "active"}


@router.post("/{user_id}/revoke-sessions")
def revoke_all_sessions(
    user_id: int,
    ctx=Depends(require_platform_role("platform_admin")),
    platform_db: Session = Depends(get_platform_db),
):
    """Sign a user out everywhere (audited)."""
    count = platform_db.query(UserSession).filter(
        UserSession.user_id == user_id, UserSession.revoked_at.is_(None)
    ).update({"revoked_at": utcnow()})
    audit_service.record(platform_db, "user", ctx.user.id, "sessions_revoked",
                        target_type="user", target_id=user_id,
                        after={"revoked_count": count})
    platform_db.commit()
    return {"revoked": count}
