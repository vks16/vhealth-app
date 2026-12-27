"""Meals API (/api/v1/meals): log structured meals or nutrients, free text on Premium, list, edit and delete, and the daily summary."""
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
from app.schemas.meals import (
    DailySummaryOut,
    MealItemOut,
    MealItemPatch,
    MealLogOut,
    MealLogPatch,
    MealLogTextCreate,
    MealNutrientsCreate,
    MealStructuredCreate,
    MealWriteResponse,
)
from app.schemas.metrics import PaginatedResponse
from app.services import idempotency_service, llm_service, meals_service

router = APIRouter(prefix="/meals", tags=["meals"])


def _check_write_rl(user_id: int, ip: str, *, is_llm: bool = False) -> None:
    """Apply the per-user write rate limit."""
    settings = get_settings()
    if is_llm:
        rate_limiter.check(f"llm:u:{user_id}", settings.rl_llm_limit, settings.rl_llm_window_seconds)
        rate_limiter.check(f"llm:ip:{ip}", settings.rl_llm_limit, settings.rl_llm_window_seconds)
    else:
        rate_limiter.check(f"write:u:{user_id}", settings.rl_write_limit, settings.rl_write_window_seconds)
        rate_limiter.check(f"write:ip:{ip}", settings.rl_write_limit, settings.rl_write_window_seconds)


@router.post("", response_model=MealWriteResponse, status_code=status.HTTP_201_CREATED)
def create_meal_structured(
    payload: MealStructuredCreate,
    request: Request,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    ctx: AuthContext = Depends(require_scope("meals:write")),
    platform_db: Session = Depends(get_platform_db),
    domain_pair: tuple[Session, str] = Depends(get_domain_db),
):
    """Log a meal from items; returns it with the day's summary. Idempotency-Key supported."""
    _check_write_rl(ctx.user.id, get_client_ip(request))
    req_hash = idempotency_service.hash_request_payload(payload.model_dump(mode="json"))
    cached = idempotency_service.lookup_idempotency(
        platform_db, ctx.user.id, "POST", "/api/v1/meals", idempotency_key, req_hash
    )
    if cached is not None:
        return JSONResponse(status_code=cached[0], content=cached[1])

    domain_db, storage_mode = domain_pair
    result = meals_service.create_structured_meal(
        platform_db, domain_db, ctx.user, storage_mode, payload,
        client_channel="api", source_app_id=ctx.app_id, source_org_id=ctx.org_id,
    )
    idempotency_service.store_idempotency(
        platform_db,
        ctx.user.id,
        "POST",
        "/api/v1/meals",
        idempotency_key,
        req_hash,
        status.HTTP_201_CREATED,
        result.model_dump(mode="json"),
    )
    return result


@router.post("/nutrients", response_model=MealWriteResponse, status_code=status.HTTP_201_CREATED)
def create_meal_nutrients(
    payload: MealNutrientsCreate,
    request: Request,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    ctx: AuthContext = Depends(require_scope("meals:write")),
    platform_db: Session = Depends(get_platform_db),
    domain_pair: tuple[Session, str] = Depends(get_domain_db),
):
    """Log a meal as total nutrients only; returns it with the day's summary."""
    _check_write_rl(ctx.user.id, get_client_ip(request))
    req_hash = idempotency_service.hash_request_payload(payload.model_dump(mode="json"))
    cached = idempotency_service.lookup_idempotency(
        platform_db, ctx.user.id, "POST", "/api/v1/meals/nutrients", idempotency_key, req_hash
    )
    if cached is not None:
        return JSONResponse(status_code=cached[0], content=cached[1])

    domain_db, storage_mode = domain_pair
    result = meals_service.create_nutrients_only_meal(
        platform_db, domain_db, ctx.user, storage_mode, payload,
        client_channel="api", source_app_id=ctx.app_id, source_org_id=ctx.org_id,
    )
    idempotency_service.store_idempotency(
        platform_db,
        ctx.user.id,
        "POST",
        "/api/v1/meals/nutrients",
        idempotency_key,
        req_hash,
        status.HTTP_201_CREATED,
        result.model_dump(mode="json"),
    )
    return result


@router.post("/log-text", response_model=MealWriteResponse, status_code=status.HTTP_201_CREATED)
async def create_meal_log_text(
    payload: MealLogTextCreate,
    request: Request,
    ctx: AuthContext = Depends(require_scope("meals:write")),
    platform_db: Session = Depends(get_platform_db),
    domain_pair: tuple[Session, str] = Depends(get_domain_db),
) -> MealWriteResponse:
    """Log a meal from free text with the server AI (Premium)."""
    _check_write_rl(ctx.user.id, get_client_ip(request), is_llm=True)
    domain_db, storage_mode = domain_pair
    return await llm_service.parse_meal_log_text(
        platform_db, domain_db, ctx.user, storage_mode, payload,
        source_app_id=ctx.app_id, source_org_id=ctx.org_id,
    )


@router.get("/daily-summary", response_model=DailySummaryOut)
def get_daily_summary(
    date: str | None = Query(default=None),
    ctx: AuthContext = Depends(require_scope("meals:read")),
    domain_pair: tuple[Session, str] = Depends(get_domain_db),
) -> DailySummaryOut:
    """A day's intake, exercise, targets and what's left (today by default)."""
    domain_db, _ = domain_pair
    return meals_service.compute_daily_summary(domain_db, ctx.user, date)


@router.get("", response_model=PaginatedResponse[MealLogOut])
def list_meals(
    from_dt: datetime | None = Query(default=None, alias="from"),
    to_dt: datetime | None = Query(default=None, alias="to"),
    meal_category: str | None = Query(default=None),
    entry_source: str | None = Query(default=None),
    q: str | None = Query(default=None),
    sort: Literal["asc", "desc"] = Query(default="desc"),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    ctx: AuthContext = Depends(require_scope("meals:read")),
    domain_pair: tuple[Session, str] = Depends(get_domain_db),
) -> PaginatedResponse[MealLogOut]:
    """The caller's meals, filtered and paged."""
    domain_db, _ = domain_pair
    items, total = meals_service.list_meals(
        domain_db,
        ctx.user.id,
        from_dt=from_dt,
        to_dt=to_dt,
        meal_category=meal_category,
        entry_source=entry_source,
        q=q,
        sort=sort,
        limit=limit,
        offset=offset,
    )
    return PaginatedResponse(items=items, total=total, limit=limit, offset=offset)


@router.get("/{meal_id}", response_model=MealLogOut)
def get_meal(
    meal_id: int,
    ctx: AuthContext = Depends(require_scope("meals:read")),
    domain_pair: tuple[Session, str] = Depends(get_domain_db),
) -> MealLogOut:
    """One meal with its items."""
    domain_db, _ = domain_pair
    return meals_service.meal_log_to_out(meals_service.get_owned_meal(domain_db, ctx.user.id, meal_id))


@router.patch("/{meal_id}", response_model=MealLogOut)
def patch_meal(
    meal_id: int,
    payload: MealLogPatch,
    ctx: AuthContext = Depends(require_scope("meals:write")),
    domain_pair: tuple[Session, str] = Depends(get_domain_db),
) -> MealLogOut:
    """Edit a meal's time, category or text."""
    domain_db, _ = domain_pair
    return meals_service.patch_meal(domain_db, ctx.user.id, meal_id, payload)


@router.delete("/{meal_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_meal(
    meal_id: int,
    ctx: AuthContext = Depends(require_scope("meals:write")),
    platform_db: Session = Depends(get_platform_db),
    domain_pair: tuple[Session, str] = Depends(get_domain_db),
) -> Response:
    """Delete a meal."""
    domain_db, storage_mode = domain_pair
    meals_service.delete_meal(platform_db, domain_db, ctx.user.id, storage_mode, meal_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.patch("/{meal_id}/items/{item_id}", response_model=MealItemOut)
def patch_meal_item(
    meal_id: int,
    item_id: int,
    payload: MealItemPatch,
    ctx: AuthContext = Depends(require_scope("meals:write")),
    domain_pair: tuple[Session, str] = Depends(get_domain_db),
) -> MealItemOut:
    """Edit one item of a meal."""
    domain_db, _ = domain_pair
    return meals_service.patch_meal_item(domain_db, ctx.user.id, meal_id, item_id, payload)


@router.delete("/{meal_id}/items/{item_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_meal_item(
    meal_id: int,
    item_id: int,
    ctx: AuthContext = Depends(require_scope("meals:write")),
    domain_pair: tuple[Session, str] = Depends(get_domain_db),
) -> Response:
    """Delete one item of a meal."""
    domain_db, _ = domain_pair
    meals_service.delete_meal_item(domain_db, ctx.user.id, meal_id, item_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
