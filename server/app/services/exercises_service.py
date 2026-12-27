"""Exercise logs: logging, editing, listing and deleting workouts."""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import func, or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.errors import VhealthError
from app.core.security import ensure_utc
from app.models.domain import ExerciseLog
from app.models.platform import User
from app.schemas.exercises import ExerciseCreate, ExerciseOut, ExercisePatch
from app.services.meters_service import assert_platform_capacity, record_platform_exercise_delta


def effective_calories_burned(ex: ExerciseLog) -> float:
    """Calories to count for a workout: verified, else entered by hand, else AI-estimated, else 0."""
    if ex.is_verified and ex.verified_calories_burned_kcal is not None:
        return float(ex.verified_calories_burned_kcal)
    if ex.manual_calories_burned_kcal is not None:
        return float(ex.manual_calories_burned_kcal)
    if ex.llm_calories_burned_kcal is not None:
        return float(ex.llm_calories_burned_kcal)
    return 0.0


def exercise_to_out(ex: ExerciseLog) -> ExerciseOut:
    """A workout as the API returns it."""
    return ExerciseOut(
        id=ex.id,
        entry_source=ex.entry_source,
        client_channel=ex.client_channel,
        external_id=ex.external_id,
        raw_input_text=ex.raw_input_text,
        performed_at=ensure_utc(ex.performed_at),
        activity_type=ex.activity_type,
        activity_name=ex.activity_name,
        duration_minutes=ex.duration_minutes,
        distance_km=ex.distance_km,
        calories_burned_kcal=round(effective_calories_burned(ex), 2),
        parse_status=ex.parse_status,
        notes=ex.notes,
        is_verified=ex.is_verified,
        created_at=ensure_utc(ex.created_at),
        updated_at=ensure_utc(ex.updated_at),
    )


def create_structured_exercise(
    platform_db: Session,
    domain_db: Session,
    user: User,
    storage_mode: str,
    payload: ExerciseCreate,
    *,
    client_channel: str = "api",
    source_app_id: int | None = None,
    source_org_id: int | None = None,
) -> ExerciseOut:
    """Log a workout from structured fields; refuses duplicate external_id (409) and checks storage capacity."""
    assert_platform_capacity(platform_db, user, storage_mode, extra_logs=1, extra_bytes=384)
    if payload.external_id:
        dup = (
            domain_db.query(ExerciseLog.id)
            .filter(ExerciseLog.user_id == user.id, ExerciseLog.external_id == payload.external_id)
            .first()
        )
        if dup is not None:
            raise VhealthError(409, "duplicate_external_id", "An exercise with this external_id already exists")

    ex = ExerciseLog(
        user_id=user.id,
        entry_source="structured",
        client_channel=client_channel,
        external_id=payload.external_id,
        raw_input_text=payload.notes,
        performed_at=ensure_utc(payload.performed_at),
        activity_type=payload.activity_type,
        activity_name=payload.activity_name.strip(),
        duration_minutes=payload.duration_minutes,
        distance_km=payload.distance_km,
        manual_calories_burned_kcal=payload.calories_burned_kcal,
        parse_status="manual",
        notes=payload.notes,
        source_app_id=source_app_id,
        source_org_id=source_org_id,
    )
    domain_db.add(ex)
    try:
        domain_db.commit()
    except IntegrityError as exc:
        domain_db.rollback()
        raise VhealthError(409, "duplicate_external_id", "Duplicate external_id or constraint violation") from exc
    domain_db.refresh(ex)

    record_platform_exercise_delta(platform_db, user.id, storage_mode, count_delta=1, bytes_delta=384)
    return exercise_to_out(ex)


def list_exercises(
    domain_db: Session,
    user_id: int,
    *,
    from_dt: datetime | None = None,
    to_dt: datetime | None = None,
    activity_type: str | None = None,
    entry_source: str | None = None,
    q: str | None = None,
    sort: str = "desc",
    limit: int = 20,
    offset: int = 0,
) -> tuple[list[ExerciseOut], int]:
    """The user's workouts filtered by time, type, source or text, sorted and paged; returns (workouts, total)."""
    query = domain_db.query(ExerciseLog).filter(ExerciseLog.user_id == user_id)
    if from_dt is not None:
        query = query.filter(ExerciseLog.performed_at >= ensure_utc(from_dt))
    if to_dt is not None:
        query = query.filter(ExerciseLog.performed_at <= ensure_utc(to_dt))
    if activity_type:
        query = query.filter(ExerciseLog.activity_type == activity_type)
    if entry_source:
        query = query.filter(ExerciseLog.entry_source == entry_source)
    if q:
        pattern = f"%{q.strip()}%"
        query = query.filter(
            or_(
                ExerciseLog.activity_name.ilike(pattern),
                ExerciseLog.notes.ilike(pattern),
                ExerciseLog.raw_input_text.ilike(pattern),
            )
        )

    total = query.with_entities(func.count(ExerciseLog.id)).scalar() or 0
    order_col = ExerciseLog.performed_at.asc() if sort == "asc" else ExerciseLog.performed_at.desc()
    rows = query.order_by(order_col, ExerciseLog.id.desc()).limit(limit).offset(offset).all()
    return [exercise_to_out(r) for r in rows], total


def get_owned_exercise(domain_db: Session, user_id: int, exercise_id: int) -> ExerciseLog:
    """One of the user's workouts; 404 if it isn't theirs."""
    ex = (
        domain_db.query(ExerciseLog)
        .filter(ExerciseLog.id == exercise_id, ExerciseLog.user_id == user_id)
        .first()
    )
    if ex is None:
        raise VhealthError(404, "not_found", "Exercise log not found")
    return ex


def patch_exercise(
    domain_db: Session, user_id: int, exercise_id: int, payload: ExercisePatch
) -> ExerciseOut:
    """Edit fields of a workout."""
    ex = get_owned_exercise(domain_db, user_id, exercise_id)
    data = payload.model_dump(exclude_unset=True)
    if "performed_at" in data and data["performed_at"] is not None:
        ex.performed_at = ensure_utc(data["performed_at"])
    if "activity_type" in data and data["activity_type"] is not None:
        ex.activity_type = data["activity_type"]
    if "activity_name" in data and data["activity_name"] is not None:
        ex.activity_name = data["activity_name"].strip()
    if "duration_minutes" in data:
        ex.duration_minutes = data["duration_minutes"]
    if "distance_km" in data:
        ex.distance_km = data["distance_km"]
    if "calories_burned_kcal" in data and data["calories_burned_kcal"] is not None:
        if ex.is_verified:
            ex.verified_calories_burned_kcal = data["calories_burned_kcal"]
        else:
            ex.manual_calories_burned_kcal = data["calories_burned_kcal"]
    if "notes" in data:
        ex.notes = data["notes"]

    domain_db.commit()
    domain_db.refresh(ex)
    return exercise_to_out(ex)


def delete_exercise(
    platform_db: Session,
    domain_db: Session,
    user_id: int,
    storage_mode: str,
    exercise_id: int,
) -> None:
    """Delete a workout and give back the storage it used."""
    ex = get_owned_exercise(domain_db, user_id, exercise_id)
    domain_db.delete(ex)
    domain_db.commit()
    record_platform_exercise_delta(platform_db, user_id, storage_mode, count_delta=-1, bytes_delta=-384)
