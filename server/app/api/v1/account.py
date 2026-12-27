"""Account data API (/api/v1/account): export everything or delete the account."""
from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, Query, Response, status
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from app.api.deps import AuthContext, get_auth_context, get_domain_db, get_platform_db
from app.schemas.auth import AccountDeleteRequest
from app.services import audit_service, export_service

router = APIRouter(prefix="/account", tags=["account"])


@router.get("/export")
def export_account(
    format: Literal["json", "csv"] = Query(default="json"),
    ctx: AuthContext = Depends(get_auth_context),
    domain_pair: tuple[Session, str] = Depends(get_domain_db),
    platform_db: Session = Depends(get_platform_db),
):
    """Download all of the caller's data as JSON or CSV."""
    domain_db, _ = domain_pair
    data, media_type = export_service.build_user_export(domain_db, ctx.user, fmt=format)
    audit_service.record(platform_db, "user", ctx.user.id, "account_exported",
                         target_type="user", target_id=ctx.user.id, after={"format": format})
    if format == "csv":
        assert isinstance(data, str)
        return Response(
            content=data,
            media_type=media_type,
            headers={"Content-Disposition": 'attachment; filename="vhealth-export.csv"'},
        )
    return JSONResponse(content=data)


@router.post("/disable", status_code=status.HTTP_204_NO_CONTENT)
@router.delete("", status_code=status.HTTP_204_NO_CONTENT)
def disable_account(
    payload: AccountDeleteRequest,
    ctx: AuthContext = Depends(get_auth_context),
    platform_db: Session = Depends(get_platform_db),
) -> Response:
    """Disable the caller's account (password required). ``DELETE /account`` does the same: accounts are never
    deleted, an admin re-enables them on request."""
    export_service.disable_account(platform_db, ctx.user, payload.password)
    audit_service.record(platform_db, "user", ctx.user.id, "account_disabled", target_type="user", target_id=ctx.user.id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
