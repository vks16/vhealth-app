"""User settings API (/api/v1/settings): storage mode and personal branding."""
from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.api.deps import AuthContext, get_auth_context, get_platform_db
from app.core.errors import VhealthError
from app.schemas.auth import UserOut
from app.schemas.profile import BrandingPut, StorageSettingsOut, StorageSettingsPut
from app.services import auth_service, storage_service

router = APIRouter(prefix="/settings", tags=["settings"])


@router.get("/storage", response_model=StorageSettingsOut)
def get_storage(
    ctx: AuthContext = Depends(get_auth_context),
    platform_db: Session = Depends(get_platform_db),
) -> StorageSettingsOut:
    """Where the caller's data lives."""
    row = storage_service.get_or_create_storage_settings(platform_db, ctx.user.id)
    return storage_service.storage_settings_out(row)


@router.put("/storage", response_model=StorageSettingsOut)
def put_storage(
    payload: StorageSettingsPut,
    ctx: AuthContext = Depends(get_auth_context),
    platform_db: Session = Depends(get_platform_db),
) -> StorageSettingsOut:
    """Switch storage mode (remote_sql needs a safe, reachable database URL)."""
    row = storage_service.update_storage_settings(platform_db, ctx.user.id, payload)
    return storage_service.storage_settings_out(row)


@router.put("/branding", response_model=UserOut)
def put_branding(
    payload: BrandingPut,
    ctx: AuthContext = Depends(get_auth_context),
    platform_db: Session = Depends(get_platform_db),
) -> UserOut:
    """Set personal branding for the hosted pages."""
    if ctx.user.plan_tier != "premium":
        raise VhealthError(
            403,
            "premium_required",
            "White-label branding requires the Premium plan",
            details={"plan_tier": ctx.user.plan_tier},
        )
    if payload.brand_display_name is not None:
        ctx.user.brand_display_name = payload.brand_display_name
    if payload.brand_logo_url is not None:
        ctx.user.brand_logo_url = payload.brand_logo_url
    if payload.brand_primary_color is not None:
        ctx.user.brand_primary_color = payload.brand_primary_color
    platform_db.commit()
    platform_db.refresh(ctx.user)
    return auth_service.build_user_out(ctx.user, storage_mode=ctx.storage_mode)
