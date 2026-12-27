"""Body metrics and habit logs (/body-metrics, /habits)."""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.core.errors import VhealthError
from app.core.security import ensure_utc
from app.models.domain import BodyMetricLog, HabitLog
from app.schemas.metrics import BodyMetricCreate, BodyMetricOut, HabitCreate, HabitOut
from app.services.meals_service import get_or_create_profile


def body_metric_to_out(row: BodyMetricLog) -> BodyMetricOut:
    """A body measurement as the API returns it."""
    return BodyMetricOut(
        id=row.id,
        recorded_at=ensure_utc(row.recorded_at),
        weight_kg=row.weight_kg,
        body_fat_pct=row.body_fat_pct,
        waist_cm=row.waist_cm,
        notes=row.notes,
        created_at=ensure_utc(row.created_at),
    )


def create_body_metric(
    domain_db: Session,
    user_id: int,
    payload: BodyMetricCreate,
    *,
    source_app_id: int | None = None,
    source_org_id: int | None = None,
) -> BodyMetricOut:
    """Log a body measurement; with ``sync_profile_weight`` also update the profile's current weight."""
    row = BodyMetricLog(
        user_id=user_id,
        recorded_at=ensure_utc(payload.recorded_at),
        weight_kg=payload.weight_kg,
        body_fat_pct=payload.body_fat_pct,
        waist_cm=payload.waist_cm,
        notes=payload.notes,
        source_app_id=source_app_id,
        source_org_id=source_org_id,
    )
    domain_db.add(row)
    if payload.sync_profile_weight:
        profile = get_or_create_profile(domain_db, user_id)
        profile.current_weight_kg = payload.weight_kg
    domain_db.commit()
    domain_db.refresh(row)
    return body_metric_to_out(row)


def list_body_metrics(
    domain_db: Session,
    user_id: int,
    *,
    from_dt: datetime | None = None,
    to_dt: datetime | None = None,
    sort: str = "desc",
    limit: int = 20,
    offset: int = 0,
) -> tuple[list[BodyMetricOut], int]:
    """The user's body measurements in a time range, sorted and paged; returns (rows, total)."""
    query = domain_db.query(BodyMetricLog).filter(BodyMetricLog.user_id == user_id)
    if from_dt is not None:
        query = query.filter(BodyMetricLog.recorded_at >= ensure_utc(from_dt))
    if to_dt is not None:
        query = query.filter(BodyMetricLog.recorded_at <= ensure_utc(to_dt))
    total = query.with_entities(func.count(BodyMetricLog.id)).scalar() or 0
    order_col = BodyMetricLog.recorded_at.asc() if sort == "asc" else BodyMetricLog.recorded_at.desc()
    rows = query.order_by(order_col, BodyMetricLog.id.desc()).limit(limit).offset(offset).all()
    return [body_metric_to_out(r) for r in rows], total


def delete_body_metric(domain_db: Session, user_id: int, metric_id: int) -> None:
    """Delete one of the user's body measurements (404 if not theirs)."""
    row = (
        domain_db.query(BodyMetricLog)
        .filter(BodyMetricLog.id == metric_id, BodyMetricLog.user_id == user_id)
        .first()
    )
    if row is None:
        raise VhealthError(404, "not_found", "Body metric entry not found")
    domain_db.delete(row)
    domain_db.commit()


def habit_to_out(row: HabitLog) -> HabitOut:
    """A habit value as the API returns it."""
    return HabitOut(
        id=row.id,
        habit_key=row.habit_key,
        value=row.value,
        unit=row.unit,
        logged_at=ensure_utc(row.logged_at),
        notes=row.notes,
        created_at=ensure_utc(row.created_at),
    )


def create_habit(
    domain_db: Session,
    user_id: int,
    payload: HabitCreate,
    *,
    source_app_id: int | None = None,
    source_org_id: int | None = None,
) -> HabitOut:
    """Log a habit value."""
    normalized_key = payload.habit_key.strip().lower().replace(" ", "_")
    row = HabitLog(
        user_id=user_id,
        habit_key=normalized_key,
        value=payload.value,
        unit=payload.unit,
        logged_at=ensure_utc(payload.logged_at),
        notes=payload.notes,
        source_app_id=source_app_id,
        source_org_id=source_org_id,
    )
    domain_db.add(row)
    domain_db.commit()
    domain_db.refresh(row)
    return habit_to_out(row)


def list_habits(
    domain_db: Session,
    user_id: int,
    *,
    habit_key: str | None = None,
    from_dt: datetime | None = None,
    to_dt: datetime | None = None,
    sort: str = "desc",
    limit: int = 20,
    offset: int = 0,
) -> tuple[list[HabitOut], int]:
    """The user's habit values, optionally for one habit and time range, sorted and paged; returns (rows, total)."""
    query = domain_db.query(HabitLog).filter(HabitLog.user_id == user_id)
    if habit_key:
        query = query.filter(HabitLog.habit_key == habit_key.strip().lower().replace(" ", "_"))
    if from_dt is not None:
        query = query.filter(HabitLog.logged_at >= ensure_utc(from_dt))
    if to_dt is not None:
        query = query.filter(HabitLog.logged_at <= ensure_utc(to_dt))
    total = query.with_entities(func.count(HabitLog.id)).scalar() or 0
    order_col = HabitLog.logged_at.asc() if sort == "asc" else HabitLog.logged_at.desc()
    rows = query.order_by(order_col, HabitLog.id.desc()).limit(limit).offset(offset).all()
    return [habit_to_out(r) for r in rows], total


def delete_habit(domain_db: Session, user_id: int, habit_id: int) -> None:
    """Delete one of the user's habit values (404 if not theirs)."""
    row = (
        domain_db.query(HabitLog)
        .filter(HabitLog.id == habit_id, HabitLog.user_id == user_id)
        .first()
    )
    if row is None:
        raise VhealthError(404, "not_found", "Habit entry not found")
    domain_db.delete(row)
    domain_db.commit()
