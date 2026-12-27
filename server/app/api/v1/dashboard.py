"""Dashboard API (/api/v1/dashboard): intake, exercise and weight over a date range."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.api.deps import AuthContext, get_domain_db, require_scope
from app.core.config import get_settings
from app.core.rate_limit import rate_limiter
from app.schemas.metrics import DashboardOut
from app.services import dashboard_service

router = APIRouter(prefix="/dashboard", tags=["dashboard"])


@router.get("", response_model=DashboardOut)
def get_dashboard(
    start_date: str | None = Query(default=None),
    end_date: str | None = Query(default=None),
    month: str | None = Query(default=None),
    year: str | None = Query(default=None),
    granularity: str | None = Query(default=None),
    include: str | None = Query(default=None),
    ctx: AuthContext = Depends(require_scope("dashboard:read")),
    domain_pair: tuple[Session, str] = Depends(get_domain_db),
) -> DashboardOut:
    """The dashboard for a date range (last 7 days by default), bucketed by day, week or month."""
    settings = get_settings()
    rate_limiter.check(
        f"dash:u:{ctx.user.id}", settings.rl_dashboard_limit, settings.rl_dashboard_window_seconds
    )
    domain_db, _ = domain_pair
    return dashboard_service.build_dashboard(
        domain_db,
        ctx.user,
        start_date=start_date,
        end_date=end_date,
        month=month,
        year=year,
        granularity=granularity,
        include=include,
    )
