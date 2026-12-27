"""Account export and deletion (GDPR-style): everything a user logged, as JSON or CSV, and deleting the account."""
from __future__ import annotations

import csv
import io
from typing import Any

from sqlalchemy.orm import Session, selectinload

from app.core.errors import VhealthError
from app.core.security import verify_password
from app.models.domain import BodyMetricLog, ExerciseLog, HabitLog, MealLog
from app.models.platform import User
from app.services.exercises_service import exercise_to_out
from app.services.meals_service import get_or_create_profile, meal_log_to_out, profile_to_out
from app.services.metrics_service import body_metric_to_out, habit_to_out


def build_user_export(
    domain_db: Session,
    user: User,
    fmt: str = "json",
) -> tuple[str | dict[str, Any], str]:
    """All of the user's data as JSON (dict) or CSV (str); returns (content, media type)."""
    profile = profile_to_out(get_or_create_profile(domain_db, user.id)).model_dump(mode="json")
    meals = [
        meal_log_to_out(m).model_dump(mode="json")
        for m in domain_db.query(MealLog)
        .options(selectinload(MealLog.items))
        .filter(MealLog.user_id == user.id)
        .order_by(MealLog.eaten_at.desc())
        .all()
    ]
    exercises = [
        exercise_to_out(e).model_dump(mode="json")
        for e in domain_db.query(ExerciseLog)
        .filter(ExerciseLog.user_id == user.id)
        .order_by(ExerciseLog.performed_at.desc())
        .all()
    ]
    body_metrics = [
        body_metric_to_out(b).model_dump(mode="json")
        for b in domain_db.query(BodyMetricLog)
        .filter(BodyMetricLog.user_id == user.id)
        .order_by(BodyMetricLog.recorded_at.desc())
        .all()
    ]
    habits = [
        habit_to_out(h).model_dump(mode="json")
        for h in domain_db.query(HabitLog)
        .filter(HabitLog.user_id == user.id)
        .order_by(HabitLog.logged_at.desc())
        .all()
    ]

    if fmt == "json":
        return (
            {
                "user": {
                    "id": user.id,
                    "email": user.email,
                    "full_name": user.full_name,
                    "timezone": user.timezone,
                    "unit_system": user.unit_system,
                    "plan_tier": user.plan_tier,
                },
                "profile": profile,
                "meals": meals,
                "exercises": exercises,
                "body_metrics": body_metrics,
                "habits": habits,
            },
            "application/json",
        )

    if fmt == "csv":
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(["record_type", "id", "timestamp", "name_or_key", "calories", "duration_or_value", "unit_or_category"])
        for m in meals:
            total_cals = sum(i["calories_kcal"] for i in m["items"])
            writer.writerow(["meal", m["id"], m["eaten_at"], m["raw_input_text"] or "", total_cals, len(m["items"]), m["meal_category"] or ""])
        for ex in exercises:
            writer.writerow(["exercise", ex["id"], ex["performed_at"], ex["activity_name"], ex["calories_burned_kcal"], ex["duration_minutes"] or "", ex["activity_type"]])
        for bm in body_metrics:
            writer.writerow(["body_metric", bm["id"], bm["recorded_at"], "weight_kg", "", bm["weight_kg"], "kg"])
        for h in habits:
            writer.writerow(["habit", h["id"], h["logged_at"], h["habit_key"], "", h["value"], h["unit"] or ""])
        return buf.getvalue(), "text/csv; charset=utf-8"

    raise VhealthError(422, "invalid_format", "format must be json or csv")


def disable_account(platform_db: Session, user: User, password: str | None) -> None:
    """Disable the person's own account (people can't delete theirs). Commits.

    Nothing is erased: health data, organizations, memberships, orders and tickets stay, so an admin can
    turn it back on (admin **Reactivate**) when they ask. Every session, refresh token and personal access
    token ends now, sign-in is refused with how to get it back, and they're emailed the same.
    Raises VhealthError(401) on a wrong password (accounts without one, Google-only, skip the check).
    """
    from app.core.config import get_settings
    from app.services import auth_service, email_service

    if user.password_hash and not verify_password(password or "", user.password_hash):
        raise VhealthError(401, "invalid_credentials", "Password confirmation failed")
    user.status, user.is_active = "disabled", False  # every token check reads is_active
    platform_db.commit()
    auth_service.revoke_all_sessions(platform_db, user.id, include_pats=True)
    contact = get_settings().support_email
    email_service.queue_email(
        platform_db, user.email, "Your Vhealth account is disabled",
        f"You disabled your Vhealth account. Your data is kept, and nobody can sign in to the account.\n\n"
        f"To use it again, email {contact} from this address and we'll turn it back on.",
        template="account_disabled")
