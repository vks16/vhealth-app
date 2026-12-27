"""Usage API (/api/v1/usage): the caller's plan and usage against limits."""
from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.api.deps import AuthContext, get_platform_db, require_scope
from app.schemas.metrics import UsageOut
from app.services import meters_service

router = APIRouter(prefix="/usage", tags=["usage"])


@router.get("", response_model=UsageOut)
def get_usage(
    ctx: AuthContext = Depends(require_scope("profile:read")),
    platform_db: Session = Depends(get_platform_db),
) -> UsageOut:
    """The caller's plan, storage mode and usage against each limit."""
    return meters_service.build_usage_out(platform_db, ctx.user, ctx.storage_mode)
