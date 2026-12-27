"""Operator endpoints (/api/v1/admin/system-stats, /ops/run) protected by ADMIN_API_KEY or a platform admin token."""
from __future__ import annotations

import hmac

from fastapi import APIRouter, Depends, Header
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.api.deps import authenticate_bearer, get_platform_db
from app.core.config import get_settings
from app.core.errors import VhealthError
from app.schemas.ops import OpsRunRequest, OpsRunResponse, SystemStatsOut
from app.services import ops_service

router = APIRouter(prefix="/admin", tags=["admin-ops"])
_bearer = HTTPBearer(auto_error=False)


def require_ops_admin(
    x_admin_api_key: str | None = Header(default=None, alias="X-Admin-Api-Key"),
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
    platform_db: Session = Depends(get_platform_db),
) -> None:
    """Allow the request with a valid X-Admin-Api-Key header or a platform admin's token; else 401/403."""
    settings = get_settings()
    configured_key = settings.admin_api_key.strip()
    if configured_key and x_admin_api_key and hmac.compare_digest(x_admin_api_key, configured_key):
        return

    if credentials is not None and credentials.scheme.lower() == "bearer" and credentials.credentials:
        ctx = authenticate_bearer(credentials.credentials, platform_db)
        if ctx.user.is_admin:
            return

    raise VhealthError(403, "forbidden", "Administrator privileges or valid X-Admin-Api-Key required")


@router.get("/system-stats", response_model=SystemStatsOut)
def get_system_stats(
    _admin: None = Depends(require_ops_admin),
    platform_db: Session = Depends(get_platform_db),
) -> SystemStatsOut:
    """Traffic, database, host stats and recommendations."""
    return SystemStatsOut.model_validate(ops_service.build_system_stats(platform_db))


@router.post("/ops/run", response_model=OpsRunResponse)
def trigger_ops_cycle(
    payload: OpsRunRequest = OpsRunRequest(),
    _admin: None = Depends(require_ops_admin),
    platform_db: Session = Depends(get_platform_db),
) -> OpsRunResponse:
    """Run the ops checks now (alerts, report, backup as requested)."""
    res = ops_service.run_ops_cycle(
        platform_db,
        send_alerts=payload.send_alerts,
        send_monthly_report=payload.send_monthly_report,
        run_backup=payload.run_backup,
        force_alert=payload.force_alert,
    )
    return OpsRunResponse.model_validate(res)
