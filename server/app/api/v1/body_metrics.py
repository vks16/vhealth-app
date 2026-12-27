"""Body metrics API (/api/v1/body-metrics): log, list and delete measurements."""
from __future__ import annotations

from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, Header, Query, Request, Response, status
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from app.api.deps import (
    AuthContext,
    get_client_ip,
    get_domain_db,
    get_platform_db,
    require_scope,
)
from app.core.config import get_settings
from app.core.rate_limit import rate_limiter
from app.schemas.metrics import BodyMetricCreate, BodyMetricOut, PaginatedResponse
from app.services import idempotency_service, metrics_service

router = APIRouter(prefix="/body-metrics", tags=["body-metrics"])


@router.post("", response_model=BodyMetricOut, status_code=status.HTTP_201_CREATED)
def create_body_metric(
    payload: BodyMetricCreate,
    request: Request,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    ctx: AuthContext = Depends(require_scope("metrics:write")),
    platform_db: Session = Depends(get_platform_db),
    domain_pair: tuple[Session, str] = Depends(get_domain_db),
):
    """Log a body measurement (Idempotency-Key supported)."""
    settings = get_settings()
    ip = get_client_ip(request)
    rate_limiter.check(f"write:u:{ctx.user.id}", settings.rl_write_limit, settings.rl_write_window_seconds)
    rate_limiter.check(f"write:ip:{ip}", settings.rl_write_limit, settings.rl_write_window_seconds)

    req_hash = idempotency_service.hash_request_payload(payload.model_dump(mode="json"))
    cached = idempotency_service.lookup_idempotency(
        platform_db, ctx.user.id, "POST", "/api/v1/body-metrics", idempotency_key, req_hash
    )
    if cached is not None:
        return JSONResponse(status_code=cached[0], content=cached[1])

    domain_db, _ = domain_pair
    result = metrics_service.create_body_metric(
        domain_db, ctx.user.id, payload, source_app_id=ctx.app_id, source_org_id=ctx.org_id,
    )
    idempotency_service.store_idempotency(
        platform_db,
        ctx.user.id,
        "POST",
        "/api/v1/body-metrics",
        idempotency_key,
        req_hash,
        status.HTTP_201_CREATED,
        result.model_dump(mode="json"),
    )
    return result


@router.get("", response_model=PaginatedResponse[BodyMetricOut])
def list_body_metrics(
    from_dt: datetime | None = Query(default=None, alias="from"),
    to_dt: datetime | None = Query(default=None, alias="to"),
    sort: Literal["asc", "desc"] = Query(default="desc"),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    ctx: AuthContext = Depends(require_scope("metrics:read")),
    domain_pair: tuple[Session, str] = Depends(get_domain_db),
) -> PaginatedResponse[BodyMetricOut]:
    """The caller's measurements, filtered and paged."""
    domain_db, _ = domain_pair
    items, total = metrics_service.list_body_metrics(
        domain_db, ctx.user.id, from_dt=from_dt, to_dt=to_dt, sort=sort, limit=limit, offset=offset
    )
    return PaginatedResponse(items=items, total=total, limit=limit, offset=offset)


@router.delete("/{metric_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_body_metric(
    metric_id: int,
    ctx: AuthContext = Depends(require_scope("metrics:write")),
    domain_pair: tuple[Session, str] = Depends(get_domain_db),
) -> Response:
    """Delete a measurement."""
    domain_db, _ = domain_pair
    metrics_service.delete_body_metric(domain_db, ctx.user.id, metric_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
