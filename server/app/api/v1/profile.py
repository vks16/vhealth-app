"""Nutrition profile API (/api/v1/profile)."""
from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.api.deps import AuthContext, get_domain_db, require_scope
from app.schemas.profile import NutritionProfileOut, NutritionProfilePatch
from app.services import meals_service

router = APIRouter(prefix="/profile", tags=["profile"])


@router.get("", response_model=NutritionProfileOut)
def get_profile(
    ctx: AuthContext = Depends(require_scope("profile:read")),
    domain_pair: tuple[Session, str] = Depends(get_domain_db),
) -> NutritionProfileOut:
    """The caller's nutrition profile."""
    domain_db, _ = domain_pair
    return meals_service.profile_to_out(meals_service.get_or_create_profile(domain_db, ctx.user.id))


@router.patch("", response_model=NutritionProfileOut)
def patch_profile(
    payload: NutritionProfilePatch,
    ctx: AuthContext = Depends(require_scope("profile:write")),
    domain_pair: tuple[Session, str] = Depends(get_domain_db),
) -> NutritionProfileOut:
    """Edit the caller's nutrition profile."""
    domain_db, _ = domain_pair
    return meals_service.update_profile(domain_db, ctx.user.id, payload)
