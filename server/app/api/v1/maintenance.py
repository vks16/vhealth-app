"""Maintenance mode: public status for the console, and the admin switch."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import get_client_ip, get_current_admin, get_platform_db
from app.models.platform import User
from app.services import audit_service, billing_details_service, maintenance_service

router = APIRouter(tags=["maintenance"])


class MaintenanceUpdate(BaseModel):
    """Turn maintenance on or off, with an optional note shown to users."""
    enabled: bool
    note: str | None = Field(default=None, max_length=maintenance_service.NOTE_MAX_LENGTH)


def _admin_view(platform_db: Session, state: maintenance_service.MaintenanceState) -> dict:
    """Maintenance state for the admin site, with who turned it on and what would block switching it off."""
    by = platform_db.query(User).filter(User.id == state.updated_by).first() if state.updated_by else None
    return {
        "enabled": state.enabled,
        "note": state.note,
        "since": state.since,
        "updated_by": {"id": by.id, "email": by.email} if by else None,
        # Shown on the toggle before anyone tries (the switch-off itself is checked in set_state).
        "billing_missing": billing_details_service.missing(platform_db),
    }


@router.get("/public/status")
def public_status(response: Response):
    """Always reachable, no sign-in, cached like the gate. The note is public."""
    state = maintenance_service.current_state()
    response.headers["Cache-Control"] = "no-store"
    return {"maintenance": state.enabled, "note": state.note}


@router.get("/platform/maintenance")
def get_maintenance(
    admin: User = Depends(get_current_admin),
    platform_db: Session = Depends(get_platform_db),
):
    """Current maintenance state (platform admins)."""
    return _admin_view(platform_db, maintenance_service.read_state(platform_db))


@router.put("/platform/maintenance")
def update_maintenance(
    payload: MaintenanceUpdate,
    request: Request,
    admin: User = Depends(get_current_admin),
    platform_db: Session = Depends(get_platform_db),
):
    """Turn maintenance on or off or change its note (platform admins; audited)."""
    before = maintenance_service.read_state(platform_db)
    state = maintenance_service.set_state(platform_db, payload.enabled, payload.note, admin.id)
    if state.enabled != before.enabled:
        action = "maintenance_enabled" if state.enabled else "maintenance_disabled"
    else:
        action = "maintenance_note_updated" if state.note != before.note else None
    if action:
        audit_service.record(
            platform_db, "user", admin.id, action, target_type="platform_setting",
            before={"enabled": before.enabled, "note": before.note},
            after={"enabled": state.enabled, "note": state.note},
            ip=get_client_ip(request), user_agent=request.headers.get("user-agent"),
        )
    return _admin_view(platform_db, state)
