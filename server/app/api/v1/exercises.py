"""Exercise API (/api/v1/exercises): log, list, edit and delete workouts; free text on Premium."""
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
from app.schemas.exercises import ExerciseCreate, ExerciseLogTextCreate, ExerciseOut, ExercisePatch
from app.schemas.metrics import PaginatedResponse
from app.services import exercises_service, idempotency_service, llm_service

router = APIRouter(prefix="/exercises", tags=["exercises"])


@router.post("", response_model=ExerciseOut, status_code=status.HTTP_201_CREATED)
def create_exercise(
    payload: ExerciseCreate,
    request: Request,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    ctx: AuthContext = Depends(require_scope("exercises:write")),
    platform_db: Session = Depends(get_platform_db),
    domain_pair: tuple[Session, str] = Depends(get_domain_db),
):
    """Log a workout from structured fields (Idempotency-Key supported)."""
    settings = get_settings()
    ip = get_client_ip(request)
    rate_limiter.check(f"write:u:{ctx.user.id}", settings.rl_write_limit, settings.rl_write_window_seconds)
    rate_limiter.check(f"write:ip:{ip}", settings.rl_write_limit, settings.rl_write_window_seconds)

    req_hash = idempotency_service.hash_request_payload(payload.model_dump(mode="json"))
    cached = idempotency_service.lookup_idempotency(
        platform_db, ctx.user.id, "POST", "/api/v1/exercises", idempotency_key, req_hash
    )
    if cached is not None:
        return JSONResponse(status_code=cached[0], content=cached[1])

    domain_db, storage_mode = domain_pair
    result = exercises_service.create_structured_exercise(
        platform_db, domain_db, ctx.user, storage_mode, payload,
        client_channel="api", source_app_id=ctx.app_id, source_org_id=ctx.org_id,
    )
    idempotency_service.store_idempotency(
        platform_db,
        ctx.user.id,
        "POST",
        "/api/v1/exercises",
        idempotency_key,
        req_hash,
        status.HTTP_201_CREATED,
        result.model_dump(mode="json"),
    )
    return result


@router.post("/log-text", response_model=ExerciseOut, status_code=status.HTTP_201_CREATED)
async def create_exercise_log_text(
    payload: ExerciseLogTextCreate,
    request: Request,
    ctx: AuthContext = Depends(require_scope("exercises:write")),
    platform_db: Session = Depends(get_platform_db),
    domain_pair: tuple[Session, str] = Depends(get_domain_db),
) -> ExerciseOut:
    """Log a workout from free text with the server AI (Premium)."""
    settings = get_settings()
    ip = get_client_ip(request)
    rate_limiter.check(f"llm:u:{ctx.user.id}", settings.rl_llm_limit, settings.rl_llm_window_seconds)
    rate_limiter.check(f"llm:ip:{ip}", settings.rl_llm_limit, settings.rl_llm_window_seconds)
    domain_db, storage_mode = domain_pair
    return await llm_service.parse_exercise_log_text(
        platform_db, domain_db, ctx.user, storage_mode, payload,
        source_app_id=ctx.app_id, source_org_id=ctx.org_id,
    )


@router.get("", response_model=PaginatedResponse[ExerciseOut])
def list_exercises(
    from_dt: datetime | None = Query(default=None, alias="from"),
    to_dt: datetime | None = Query(default=None, alias="to"),
    activity_type: str | None = Query(default=None),
    entry_source: str | None = Query(default=None),
    q: str | None = Query(default=None),
    sort: Literal["asc", "desc"] = Query(default="desc"),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    ctx: AuthContext = Depends(require_scope("exercises:read")),
    domain_pair: tuple[Session, str] = Depends(get_domain_db),
) -> PaginatedResponse[ExerciseOut]:
    """The caller's workouts, filtered and paged."""
    domain_db, _ = domain_pair
    items, total = exercises_service.list_exercises(
        domain_db,
        ctx.user.id,
        from_dt=from_dt,
        to_dt=to_dt,
        activity_type=activity_type,
        entry_source=entry_source,
        q=q,
        sort=sort,
        limit=limit,
        offset=offset,
    )
    return PaginatedResponse(items=items, total=total, limit=limit, offset=offset)


@router.get("/{exercise_id}", response_model=ExerciseOut)
def get_exercise(
    exercise_id: int,
    ctx: AuthContext = Depends(require_scope("exercises:read")),
    domain_pair: tuple[Session, str] = Depends(get_domain_db),
) -> ExerciseOut:
    """One workout."""
    domain_db, _ = domain_pair
    return exercises_service.exercise_to_out(exercises_service.get_owned_exercise(domain_db, ctx.user.id, exercise_id))


@router.patch("/{exercise_id}", response_model=ExerciseOut)
def patch_exercise(
    exercise_id: int,
    payload: ExercisePatch,
    ctx: AuthContext = Depends(require_scope("exercises:write")),
    domain_pair: tuple[Session, str] = Depends(get_domain_db),
) -> ExerciseOut:
    """Edit a workout."""
    domain_db, _ = domain_pair
    return exercises_service.patch_exercise(domain_db, ctx.user.id, exercise_id, payload)


@router.delete("/{exercise_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_exercise(
    exercise_id: int,
    ctx: AuthContext = Depends(require_scope("exercises:write")),
    platform_db: Session = Depends(get_platform_db),
    domain_pair: tuple[Session, str] = Depends(get_domain_db),
) -> Response:
    """Delete a workout."""
    domain_db, storage_mode = domain_pair
    exercises_service.delete_exercise(platform_db, domain_db, ctx.user.id, storage_mode, exercise_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
