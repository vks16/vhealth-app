"""Meals and the nutrition profile: logging, editing, listing, and the daily summary.

Health data is read and written through ``domain_db`` (the platform database, or the user's own
database for remote_sql storage); usage counters go to ``platform_db``.
"""
from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import func, or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from app.core.errors import VhealthError
from app.core.security import ensure_utc, utcnow
from app.models.domain import ExerciseLog, MealItem, MealLog, UserNutritionProfile
from app.models.platform import User
from app.schemas.meals import (
    DailyIntakeOut,
    DailyOutflowOut,
    DailySummaryOut,
    MealItemOut,
    MealItemPatch,
    MealLogOut,
    MealLogPatch,
    MealNutrientsCreate,
    MealStructuredCreate,
    MealWriteResponse,
    NutritionTargetsOut,
)
from app.schemas.profile import NutritionProfileOut, NutritionProfilePatch
from app.services.meters_service import assert_platform_capacity, record_platform_meal_delta


def get_or_create_profile(domain_db: Session, user_id: int) -> UserNutritionProfile:
    """The user's nutrition profile, created empty on first use."""
    profile = (
        domain_db.query(UserNutritionProfile)
        .filter(UserNutritionProfile.user_id == user_id)
        .first()
    )
    if profile is None:
        profile = UserNutritionProfile(user_id=user_id, allergies_json=[])
        domain_db.add(profile)
        domain_db.commit()
        domain_db.refresh(profile)
    return profile


def profile_to_out(profile: UserNutritionProfile) -> NutritionProfileOut:
    """A nutrition profile as the API returns it."""
    return NutritionProfileOut(
        age=profile.age,
        sex=profile.sex,
        height_cm=profile.height_cm,
        current_weight_kg=profile.current_weight_kg,
        target_weight_kg=profile.target_weight_kg,
        goal_type=profile.goal_type,
        activity_level=profile.activity_level,
        diet_type=profile.diet_type,
        allergies=list(profile.allergies_json or []),
        daily_calorie_target_kcal=profile.daily_calorie_target_kcal,
        daily_protein_target_g=profile.daily_protein_target_g,
        daily_carbs_target_g=profile.daily_carbs_target_g,
        daily_fat_target_g=profile.daily_fat_target_g,
        daily_fiber_target_g=profile.daily_fiber_target_g,
        clinical_notes=profile.clinical_notes,
        updated_at=profile.updated_at,
    )


def update_profile(
    domain_db: Session, user_id: int, payload: NutritionProfilePatch
) -> NutritionProfileOut:
    """Apply the fields that were sent to the profile and save it."""
    profile = get_or_create_profile(domain_db, user_id)
    data = payload.model_dump(exclude_unset=True)
    if "allergies" in data:
        profile.allergies_json = list(data.pop("allergies") or [])
    for key, val in data.items():
        setattr(profile, key, val)
    domain_db.commit()
    domain_db.refresh(profile)
    return profile_to_out(profile)


def effective_item_macro(item: MealItem, field: str) -> float:
    """The value to count for one nutrient of a meal item: verified, else entered by hand, else AI-estimated, else 0."""
    if item.is_verified:
        v = getattr(item, f"verified_{field}")
        if v is not None:
            return float(v)
    m = getattr(item, f"manual_{field}")
    if m is not None:
        return float(m)
    l = getattr(item, f"llm_{field}")
    if l is not None:
        return float(l)
    return 0.0


def meal_item_to_out(item: MealItem) -> MealItemOut:
    """A meal item as the API returns it, with effective nutrient values."""
    return MealItemOut(
        id=item.id,
        cleaned_food_name=item.cleaned_food_name,
        portion_text=item.portion_text,
        estimated_grams=item.estimated_grams,
        catalog_food_id=item.catalog_food_id,
        calories_kcal=round(effective_item_macro(item, "calories_kcal"), 2),
        protein_g=round(effective_item_macro(item, "protein_g"), 2),
        carbs_g=round(effective_item_macro(item, "carbs_g"), 2),
        fat_g=round(effective_item_macro(item, "fat_g"), 2),
        fiber_g=round(effective_item_macro(item, "fiber_g"), 2),
        micronutrients=dict(item.micronutrients_json or {}),
        coaching_note=item.coaching_note,
        is_verified=item.is_verified,
    )


def meal_log_to_out(meal: MealLog) -> MealLogOut:
    """A meal with its items as the API returns it."""
    return MealLogOut(
        id=meal.id,
        entry_source=meal.entry_source,
        client_channel=meal.client_channel,
        external_id=meal.external_id,
        raw_input_text=meal.raw_input_text,
        eaten_at=ensure_utc(meal.eaten_at),
        meal_category=meal.meal_category,
        parse_status=meal.parse_status,
        items=[meal_item_to_out(i) for i in meal.items],
        created_at=ensure_utc(meal.created_at),
        updated_at=ensure_utc(meal.updated_at),
    )


def compute_daily_summary(
    domain_db: Session,
    user: User,
    date_str: str | None = None,
) -> DailySummaryOut:
    """A day's intake, exercise, net calories, targets and what's left, in the user's timezone.

    Args:
        date_str: YYYY-MM-DD in the user's timezone; today when omitted.
    Raises:
        VhealthError(422, "invalid_date").
    """
    tz = ZoneInfo(user.timezone)
    if date_str:
        try:
            local_day = date.fromisoformat(date_str)
        except ValueError as exc:
            raise VhealthError(422, "invalid_date", "date must be YYYY-MM-DD") from exc
    else:
        local_day = utcnow().astimezone(tz).date()

    start_utc = datetime.combine(local_day, time.min, tzinfo=tz).astimezone(timezone.utc)
    end_utc = datetime.combine(local_day + timedelta(days=1), time.min, tzinfo=tz).astimezone(timezone.utc)

    meals = (
        domain_db.query(MealLog)
        .options(selectinload(MealLog.items))
        .filter(
            MealLog.user_id == user.id,
            MealLog.eaten_at >= start_utc,
            MealLog.eaten_at < end_utc,
            MealLog.parse_status != "failed",
        )
        .all()
    )
    exercises = (
        domain_db.query(ExerciseLog)
        .filter(
            ExerciseLog.user_id == user.id,
            ExerciseLog.performed_at >= start_utc,
            ExerciseLog.performed_at < end_utc,
            ExerciseLog.parse_status != "failed",
        )
        .all()
    )

    cals = prot = carbs = fat = fiber = 0.0
    for m in meals:
        for item in m.items:
            cals += effective_item_macro(item, "calories_kcal")
            prot += effective_item_macro(item, "protein_g")
            carbs += effective_item_macro(item, "carbs_g")
            fat += effective_item_macro(item, "fat_g")
            fiber += effective_item_macro(item, "fiber_g")

    burned = mins = 0.0
    for ex in exercises:
        if ex.is_verified and ex.verified_calories_burned_kcal is not None:
            burned += float(ex.verified_calories_burned_kcal)
        elif ex.manual_calories_burned_kcal is not None:
            burned += float(ex.manual_calories_burned_kcal)
        elif ex.llm_calories_burned_kcal is not None:
            burned += float(ex.llm_calories_burned_kcal)
        if ex.duration_minutes is not None:
            mins += float(ex.duration_minutes)

    profile = get_or_create_profile(domain_db, user.id)
    targets = NutritionTargetsOut(
        calories_kcal=profile.daily_calorie_target_kcal,
        protein_g=profile.daily_protein_target_g,
        carbs_g=profile.daily_carbs_target_g,
        fat_g=profile.daily_fat_target_g,
        fiber_g=profile.daily_fiber_target_g,
    )

    def _rem(target: float | None, actual: float) -> float | None:
        """Target minus actual, or None when there's no target."""
        return None if target is None else round(target - actual, 2)

    remaining = NutritionTargetsOut(
        calories_kcal=_rem(targets.calories_kcal, cals),
        protein_g=_rem(targets.protein_g, prot),
        carbs_g=_rem(targets.carbs_g, carbs),
        fat_g=_rem(targets.fat_g, fat),
        fiber_g=_rem(targets.fiber_g, fiber),
    )

    return DailySummaryOut(
        date=local_day.isoformat(),
        timezone=user.timezone,
        intake=DailyIntakeOut(
            calories_kcal=round(cals, 2),
            protein_g=round(prot, 2),
            carbs_g=round(carbs, 2),
            fat_g=round(fat, 2),
            fiber_g=round(fiber, 2),
        ),
        outflow=DailyOutflowOut(
            calories_burned_kcal=round(burned, 2),
            duration_minutes=round(mins, 2),
        ),
        net_calories_kcal=round(cals - burned, 2),
        targets=targets,
        remaining=remaining,
    )


def _check_external_id(domain_db: Session, user_id: int, external_id: str | None) -> None:
    """Refuse (409) a second meal with the same client-supplied external_id, so retries don't duplicate."""
    if not external_id:
        return
    dup = (
        domain_db.query(MealLog.id)
        .filter(MealLog.user_id == user_id, MealLog.external_id == external_id)
        .first()
    )
    if dup is not None:
        raise VhealthError(409, "duplicate_external_id", "A meal with this external_id already exists")


def create_structured_meal(
    platform_db: Session,
    domain_db: Session,
    user: User,
    storage_mode: str,
    payload: MealStructuredCreate,
    *,
    client_channel: str = "api",
    source_app_id: int | None = None,
    source_org_id: int | None = None,
) -> MealWriteResponse:
    """Log a meal from structured items (Free tier) and return it with the day's summary.

    Checks the plan's storage capacity first and records which app/org wrote it.
    """
    assert_platform_capacity(
        platform_db,
        user,
        storage_mode,
        extra_logs=1,
        extra_bytes=400 + len(payload.items) * 256,
    )
    _check_external_id(domain_db, user.id, payload.external_id)

    eaten_at = ensure_utc(payload.eaten_at)
    meal = MealLog(
        user_id=user.id,
        entry_source="structured",
        client_channel=client_channel,
        external_id=payload.external_id,
        raw_input_text=payload.note,
        eaten_at=eaten_at,
        meal_category=payload.meal_category,
        parse_status="manual",
        source_app_id=source_app_id,
        source_org_id=source_org_id,
    )
    for item in payload.items:
        meal.items.append(
            MealItem(
                user_id=user.id,
                catalog_food_id=item.catalog_food_id,
                cleaned_food_name=item.cleaned_food_name,
                portion_text=item.portion_text,
                estimated_grams=item.estimated_grams,
                manual_calories_kcal=item.calories_kcal,
                manual_protein_g=item.protein_g,
                manual_carbs_g=item.carbs_g,
                manual_fat_g=item.fat_g,
                manual_fiber_g=item.fiber_g,
                micronutrients_json=dict(item.micronutrients),
                coaching_note=item.coaching_note,
            )
        )
    domain_db.add(meal)
    try:
        domain_db.commit()
    except IntegrityError as exc:
        domain_db.rollback()
        raise VhealthError(409, "duplicate_external_id", "Duplicate external_id or constraint violation") from exc
    domain_db.refresh(meal)

    record_platform_meal_delta(
        platform_db,
        user.id,
        storage_mode,
        count_delta=1,
        bytes_delta=400 + len(meal.items) * 256,
    )
    local_day = ensure_utc(meal.eaten_at).astimezone(ZoneInfo(user.timezone)).date().isoformat()
    return MealWriteResponse(
        meal=meal_log_to_out(meal),
        daily=compute_daily_summary(domain_db, user, local_day),
    )


def create_nutrients_only_meal(
    platform_db: Session,
    domain_db: Session,
    user: User,
    storage_mode: str,
    payload: MealNutrientsCreate,
    *,
    client_channel: str = "api",
    source_app_id: int | None = None,
    source_org_id: int | None = None,
) -> MealWriteResponse:
    """Log a meal as total nutrients only (one synthetic item) and return it with the day's summary."""
    assert_platform_capacity(platform_db, user, storage_mode, extra_logs=1, extra_bytes=512)
    _check_external_id(domain_db, user.id, payload.external_id)

    eaten_at = ensure_utc(payload.eaten_at)
    label = (payload.label or "Direct nutrient entry").strip() or "Direct nutrient entry"
    meal = MealLog(
        user_id=user.id,
        entry_source="nutrients_only",
        client_channel=client_channel,
        external_id=payload.external_id,
        raw_input_text=label,
        eaten_at=eaten_at,
        meal_category=payload.meal_category,
        parse_status="manual",
        source_app_id=source_app_id,
        source_org_id=source_org_id,
    )
    meal.items.append(
        MealItem(
            user_id=user.id,
            cleaned_food_name=label,
            manual_calories_kcal=payload.calories_kcal,
            manual_protein_g=payload.protein_g,
            manual_carbs_g=payload.carbs_g,
            manual_fat_g=payload.fat_g,
            manual_fiber_g=payload.fiber_g,
            micronutrients_json=dict(payload.micronutrients),
        )
    )
    domain_db.add(meal)
    try:
        domain_db.commit()
    except IntegrityError as exc:
        domain_db.rollback()
        raise VhealthError(409, "duplicate_external_id", "Duplicate external_id or constraint violation") from exc
    domain_db.refresh(meal)

    record_platform_meal_delta(
        platform_db,
        user.id,
        storage_mode,
        count_delta=1,
        bytes_delta=512,
    )
    local_day = ensure_utc(meal.eaten_at).astimezone(ZoneInfo(user.timezone)).date().isoformat()
    return MealWriteResponse(
        meal=meal_log_to_out(meal),
        daily=compute_daily_summary(domain_db, user, local_day),
    )


def list_meals(
    domain_db: Session,
    user_id: int,
    *,
    from_dt: datetime | None = None,
    to_dt: datetime | None = None,
    meal_category: str | None = None,
    entry_source: str | None = None,
    q: str | None = None,
    sort: str = "desc",
    limit: int = 20,
    offset: int = 0,
) -> tuple[list[MealLogOut], int]:
    """The user's meals filtered by time, category, source or text, sorted and paged; returns (meals, total)."""
    query = domain_db.query(MealLog).filter(MealLog.user_id == user_id)
    if from_dt is not None:
        query = query.filter(MealLog.eaten_at >= ensure_utc(from_dt))
    if to_dt is not None:
        query = query.filter(MealLog.eaten_at <= ensure_utc(to_dt))
    if meal_category:
        query = query.filter(MealLog.meal_category == meal_category)
    if entry_source:
        query = query.filter(MealLog.entry_source == entry_source)
    if q:
        pattern = f"%{q.strip()}%"
        query = query.filter(
            or_(
                MealLog.raw_input_text.ilike(pattern),
                MealLog.items.any(MealItem.cleaned_food_name.ilike(pattern)),
            )
        )

    total = query.with_entities(func.count(MealLog.id)).scalar() or 0
    order_col = MealLog.eaten_at.asc() if sort == "asc" else MealLog.eaten_at.desc()
    rows = (
        query.options(selectinload(MealLog.items))
        .order_by(order_col, MealLog.id.desc())
        .limit(limit)
        .offset(offset)
        .all()
    )
    return [meal_log_to_out(r) for r in rows], total


def get_owned_meal(domain_db: Session, user_id: int, meal_id: int) -> MealLog:
    """One of the user's meals with its items; 404 if it isn't theirs."""
    meal = (
        domain_db.query(MealLog)
        .options(selectinload(MealLog.items))
        .filter(MealLog.id == meal_id, MealLog.user_id == user_id)
        .first()
    )
    if meal is None:
        raise VhealthError(404, "not_found", "Meal log not found")
    return meal


def patch_meal(domain_db: Session, user_id: int, meal_id: int, payload: MealLogPatch) -> MealLogOut:
    """Edit a meal's time, category or raw text."""
    meal = get_owned_meal(domain_db, user_id, meal_id)
    data = payload.model_dump(exclude_unset=True)
    if "eaten_at" in data and data["eaten_at"] is not None:
        meal.eaten_at = ensure_utc(data["eaten_at"])
    if "meal_category" in data:
        meal.meal_category = data["meal_category"]
    if "raw_input_text" in data:
        meal.raw_input_text = data["raw_input_text"]
    domain_db.commit()
    domain_db.refresh(meal)
    return meal_log_to_out(meal)


def delete_meal(
    platform_db: Session,
    domain_db: Session,
    user_id: int,
    storage_mode: str,
    meal_id: int,
) -> None:
    """Delete a meal and its items and give back the storage it used."""
    meal = get_owned_meal(domain_db, user_id, meal_id)
    item_count = len(meal.items)
    domain_db.delete(meal)
    domain_db.commit()
    record_platform_meal_delta(
        platform_db,
        user_id,
        storage_mode,
        count_delta=-1,
        bytes_delta=-(400 + item_count * 256),
    )


def patch_meal_item(
    domain_db: Session,
    user_id: int,
    meal_id: int,
    item_id: int,
    payload: MealItemPatch,
) -> MealItemOut:
    """Edit one item of a meal (portion, grams, nutrients, coaching note)."""
    item = (
        domain_db.query(MealItem)
        .filter(
            MealItem.id == item_id,
            MealItem.meal_log_id == meal_id,
            MealItem.user_id == user_id,
        )
        .first()
    )
    if item is None:
        raise VhealthError(404, "not_found", "Meal item not found")

    data = payload.model_dump(exclude_unset=True)
    if "cleaned_food_name" in data and data["cleaned_food_name"] is not None:
        item.cleaned_food_name = data["cleaned_food_name"]
    if "portion_text" in data:
        item.portion_text = data["portion_text"]
    if "estimated_grams" in data:
        item.estimated_grams = data["estimated_grams"]
    if "micronutrients" in data and data["micronutrients"] is not None:
        item.micronutrients_json = dict(data["micronutrients"])
    if "coaching_note" in data:
        item.coaching_note = data["coaching_note"]

    macro_map = {
        "calories_kcal": "calories_kcal",
        "protein_g": "protein_g",
        "carbs_g": "carbs_g",
        "fat_g": "fat_g",
        "fiber_g": "fiber_g",
    }
    prefix = "verified_" if item.is_verified else "manual_"
    for field_name, suffix in macro_map.items():
        if field_name in data and data[field_name] is not None:
            setattr(item, f"{prefix}{suffix}", data[field_name])

    domain_db.commit()
    domain_db.refresh(item)
    return meal_item_to_out(item)


def delete_meal_item(
    domain_db: Session,
    user_id: int,
    meal_id: int,
    item_id: int,
) -> None:
    """Delete one item of a meal."""
    item = (
        domain_db.query(MealItem)
        .filter(
            MealItem.id == item_id,
            MealItem.meal_log_id == meal_id,
            MealItem.user_id == user_id,
        )
        .first()
    )
    if item is None:
        raise VhealthError(404, "not_found", "Meal item not found")
    domain_db.delete(item)
    domain_db.commit()
