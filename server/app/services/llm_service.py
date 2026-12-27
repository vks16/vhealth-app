"""Server AI (Premium): parse free-text meals and workouts, daily recommendations and generated plans.

Calls an OpenAI-compatible endpoint (LLM_BASE_URL); the model must return JSON matching the
private result models here, and is retried once with the validation error if it doesn't.
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from typing import Any, Literal
from zoneinfo import ZoneInfo

import httpx
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.errors import VhealthError
from app.core.security import ensure_utc, utcnow
from app.models.domain import ExerciseLog, FoodNutritionCatalog, MealItem, MealLog
from app.models.platform import User
from app.schemas.exercises import ExerciseLogTextCreate, ExerciseOut
from app.schemas.meals import MealLogTextCreate, MealWriteResponse
from app.services.exercises_service import exercise_to_out
from app.services.meals_service import compute_daily_summary, get_or_create_profile, meal_log_to_out
from app.services.meters_service import (
    assert_and_increment_llm_call,
    assert_platform_capacity,
    record_platform_exercise_delta,
    record_platform_meal_delta,
)


class _LlmMealItem(BaseModel):
    """One food as the model must return it."""
    cleaned_food_name: str = Field(min_length=1, max_length=200)
    portion_text: str | None = Field(default=None, max_length=200)
    estimated_grams: float | None = Field(default=None, ge=0)
    calories_kcal: float = Field(ge=0)
    protein_g: float = Field(default=0.0, ge=0)
    carbs_g: float = Field(default=0.0, ge=0)
    fat_g: float = Field(default=0.0, ge=0)
    fiber_g: float = Field(default=0.0, ge=0)
    micronutrients: dict[str, Any] = Field(default_factory=dict)
    coaching_note: str | None = None


class _LlmMealResult(BaseModel):
    """A parsed meal as the model must return it."""
    meal_category: Literal["breakfast", "lunch", "dinner", "snack", "other"] = "other"
    eaten_at_local: str | None = None
    items: list[_LlmMealItem] = Field(min_length=1)
    notes: str | None = None


class _LlmExerciseResult(BaseModel):
    """A parsed workout as the model must return it."""
    activity_type: Literal["cardio", "strength", "mobility", "sport", "daily_activity", "other"] = "other"
    activity_name: str = Field(min_length=1, max_length=200)
    performed_at_local: str | None = None
    duration_minutes: float | None = Field(default=None, ge=0)
    distance_km: float | None = Field(default=None, ge=0)
    calories_burned_kcal: float = Field(ge=0)
    notes: str | None = None


def _strip_code_fences(raw: str) -> str:
    """Remove a ```json fence the model may wrap its answer in."""
    txt = raw.strip()
    m = re.match(r"^```(?:json)?\s*\n?(.*?)\n?```$", txt, flags=re.DOTALL | re.IGNORECASE)
    return m.group(1).strip() if m else txt


def _resolve_timestamp(explicit: datetime | None, extracted_local: str | None, tz_name: str) -> datetime:
    """When it happened: the explicit time if given, else the model's local time in the user's timezone, else now."""
    if explicit is not None:
        return ensure_utc(explicit)
    if extracted_local:
        try:
            parsed = datetime.fromisoformat(extracted_local.replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=ZoneInfo(tz_name))
            return parsed.astimezone(timezone.utc)
        except Exception:
            pass
    return utcnow()


def _match_catalog_food(platform_db: Session, candidate_name: str) -> FoodNutritionCatalog | None:
    """Find a catalog food whose name or alias matches the model's food name (normalised), or None."""
    norm = re.sub(r"[^a-z0-9\s]", "", candidate_name.lower()).strip()
    if not norm:
        return None
    foods = platform_db.query(FoodNutritionCatalog).all()
    for food in foods:
        if food.canonical_name.lower() == norm:
            return food
        if any(a.lower() == norm for a in (food.aliases_json or [])):
            return food
    return None


async def _call_openai_compat(messages: list[dict[str, str]]) -> dict[str, Any]:
    """POST a chat completion to LLM_BASE_URL and return the JSON response. Raises VhealthError(502) on failure."""
    settings = get_settings()
    base = settings.llm_base_url.rstrip("/")
    url = f"{base}/chat/completions"
    headers = {
        "Authorization": f"Bearer {settings.llm_api_key}",
        "Content-Type": "application/json",
    }
    body = {
        "model": settings.llm_model,
        "temperature": 0.1,
        "response_format": {"type": "json_object"},
        "messages": messages,
    }
    async with httpx.AsyncClient(timeout=settings.llm_timeout_seconds) as client:
        resp = await client.post(url, headers=headers, json=body)
        resp.raise_for_status()
        return resp.json()


async def _extract_json_with_retry(
    system_prompt: str, user_prompt: str, schema_cls: type[BaseModel]
) -> tuple[BaseModel, dict[str, Any]]:
    """Ask the model for JSON matching ``schema_cls``; retry once with the error if it doesn't validate. Returns (parsed, raw response)."""
    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_prompt},
    ]
    last_raw: dict[str, Any] = {}
    for attempt in range(2):
        try:
            raw_resp = await _call_openai_compat(messages)
            last_raw = raw_resp
            content = raw_resp["choices"][0]["message"]["content"]
            cleaned = _strip_code_fences(content)
            parsed_dict = json.loads(cleaned)
            validated = schema_cls.model_validate(parsed_dict)
            return validated, raw_resp
        except (httpx.HTTPError, KeyError, IndexError) as exc:
            raise VhealthError(503, "llm_unavailable", "Server AI provider is unavailable") from exc
        except (json.JSONDecodeError, ValidationError, ValueError) as exc:
            if attempt == 0:
                messages.append({"role": "assistant", "content": str(last_raw.get("choices", [{}])[0].get("message", {}).get("content", ""))})
                messages.append(
                    {
                        "role": "user",
                        "content": f"Your JSON was invalid ({exc}). Reply ONLY with valid JSON matching the schema.",
                    }
                )
            else:
                raise VhealthError(503, "llm_invalid_json", "Server AI returned invalid structured output") from exc
    raise VhealthError(503, "llm_invalid_json", "Server AI returned invalid structured output")


async def parse_meal_log_text(
    platform_db: Session,
    domain_db: Session,
    user: User,
    storage_mode: str,
    payload: MealLogTextCreate,
    *,
    source_app_id: int | None = None,
    source_org_id: int | None = None,
) -> MealWriteResponse:
    """Turn free text ("2 roti and dal") into a logged meal with items, preferring catalog nutrients; returns the meal and day summary."""
    # Strict Premium entitlement check BEFORE any LLM call
    assert_and_increment_llm_call(platform_db, user, org_id=source_org_id, credits=1)
    assert_platform_capacity(platform_db, user, storage_mode, extra_logs=1, extra_bytes=768)

    settings = get_settings()
    pending_ts = ensure_utc(payload.eaten_at)
    meal = MealLog(
        user_id=user.id,
        entry_source="llm",
        client_channel="api",
        raw_input_text=payload.text,
        eaten_at=pending_ts,
        llm_provider=settings.llm_base_url,
        llm_model=settings.llm_model,
        parse_status="pending",
        source_app_id=source_app_id,
        source_org_id=source_org_id,
    )
    domain_db.add(meal)
    domain_db.commit()
    domain_db.refresh(meal)

    now_local = utcnow().astimezone(ZoneInfo(user.timezone)).isoformat()
    system_prompt = (
        "You are a nutrition logging assistant. Respond ONLY with a single JSON object (no markdown, no medical advice). "
        "Required schema: {\"meal_category\": \"breakfast|lunch|dinner|snack|other\", "
        "\"eaten_at_local\": \"YYYY-MM-DDTHH:MM:SS or null\", "
        "\"items\": [{\"cleaned_food_name\": \"string\", \"portion_text\": \"string\", \"estimated_grams\": 100.0, "
        "\"calories_kcal\": 0.0, \"protein_g\": 0.0, \"carbs_g\": 0.0, \"fat_g\": 0.0, \"fiber_g\": 0.0, "
        "\"micronutrients\": {\"sodium_mg\": 0.0, \"iron_mg\": 0.0, \"calcium_mg\": 0.0, \"vitamin_c_mg\": 0.0}, "
        "\"coaching_note\": \"brief optional note\"}], \"notes\": \"optional note\"}. "
        "All numeric fields must be non-negative numbers. Estimate realistic portions for Indian and global foods."
    )
    user_prompt = f"User timezone: {user.timezone}. Current local time: {now_local}. Text: {payload.text}"

    try:
        parsed_raw, llm_raw = await _extract_json_with_retry(system_prompt, user_prompt, _LlmMealResult)
        parsed: _LlmMealResult = parsed_raw  # type: ignore[assignment]
    except VhealthError:
        meal.parse_status = "failed"
        domain_db.commit()
        raise

    meal.eaten_at = _resolve_timestamp(payload.eaten_at, parsed.eaten_at_local, user.timezone)
    meal.meal_category = parsed.meal_category
    meal.llm_raw_response_json = llm_raw
    meal.parse_status = "parsed"

    for item in parsed.items:
        cat = _match_catalog_food(platform_db, item.cleaned_food_name)
        grams = item.estimated_grams
        if cat is not None and grams is not None and grams > 0:
            factor = grams / 100.0
            cals = cat.calories_per_100g * factor
            prot = cat.protein_per_100g * factor
            carbs = cat.carbs_per_100g * factor
            fat = cat.fat_per_100g * factor
            fiber = cat.fiber_per_100g * factor
        else:
            cals = item.calories_kcal
            prot = item.protein_g
            carbs = item.carbs_g
            fat = item.fat_g
            fiber = item.fiber_g

        meal.items.append(
            MealItem(
                user_id=user.id,
                catalog_food_id=cat.id if cat else None,
                cleaned_food_name=item.cleaned_food_name,
                portion_text=item.portion_text,
                estimated_grams=item.estimated_grams,
                llm_calories_kcal=round(cals, 2),
                llm_protein_g=round(prot, 2),
                llm_carbs_g=round(carbs, 2),
                llm_fat_g=round(fat, 2),
                llm_fiber_g=round(fiber, 2),
                micronutrients_json=dict(item.micronutrients),
                coaching_note=item.coaching_note,
            )
        )

    domain_db.commit()
    domain_db.refresh(meal)
    record_platform_meal_delta(
        platform_db, user.id, storage_mode, count_delta=1, bytes_delta=512 + len(meal.items) * 256
    )
    local_day = ensure_utc(meal.eaten_at).astimezone(ZoneInfo(user.timezone)).date().isoformat()
    return MealWriteResponse(
        meal=meal_log_to_out(meal),
        daily=compute_daily_summary(domain_db, user, local_day),
    )


async def parse_exercise_log_text(
    platform_db: Session,
    domain_db: Session,
    user: User,
    storage_mode: str,
    payload: ExerciseLogTextCreate,
    *,
    source_app_id: int | None = None,
    source_org_id: int | None = None,
) -> ExerciseOut:
    """Turn free text ("ran 5 km") into a logged workout."""
    assert_and_increment_llm_call(platform_db, user, org_id=source_org_id, credits=1)
    assert_platform_capacity(platform_db, user, storage_mode, extra_logs=1, extra_bytes=512)

    settings = get_settings()
    profile = get_or_create_profile(domain_db, user.id)
    ex = ExerciseLog(
        user_id=user.id,
        entry_source="llm",
        client_channel="api",
        raw_input_text=payload.text,
        performed_at=ensure_utc(payload.performed_at),
        activity_type="other",
        activity_name="pending",
        llm_provider=settings.llm_base_url,
        llm_model=settings.llm_model,
        parse_status="pending",
        source_app_id=source_app_id,
        source_org_id=source_org_id,
    )
    domain_db.add(ex)
    domain_db.commit()
    domain_db.refresh(ex)

    now_local = utcnow().astimezone(ZoneInfo(user.timezone)).isoformat()
    weight_info = f"User weight_kg={profile.current_weight_kg}." if profile.current_weight_kg else ""
    system_prompt = (
        "You are an exercise logging assistant. Respond ONLY with a single JSON object (no markdown). "
        "Required schema: {\"activity_type\": \"cardio|strength|mobility|sport|daily_activity|other\", "
        "\"activity_name\": \"string\", \"performed_at_local\": \"YYYY-MM-DDTHH:MM:SS or null\", "
        "\"duration_minutes\": 30.0, \"distance_km\": null, \"calories_burned_kcal\": 200.0, \"notes\": \"optional\"}. "
        "Use non-negative finite numbers."
    )
    user_prompt = f"Timezone: {user.timezone}. Current local time: {now_local}. {weight_info} Text: {payload.text}"

    try:
        parsed_raw, llm_raw = await _extract_json_with_retry(system_prompt, user_prompt, _LlmExerciseResult)
        parsed: _LlmExerciseResult = parsed_raw  # type: ignore[assignment]
    except VhealthError:
        ex.parse_status = "failed"
        domain_db.commit()
        raise

    ex.performed_at = _resolve_timestamp(payload.performed_at, parsed.performed_at_local, user.timezone)
    ex.activity_type = parsed.activity_type
    ex.activity_name = parsed.activity_name
    ex.duration_minutes = parsed.duration_minutes
    ex.distance_km = parsed.distance_km
    ex.llm_calories_burned_kcal = parsed.calories_burned_kcal
    ex.llm_raw_response_json = llm_raw
    ex.parse_status = "parsed"
    ex.notes = parsed.notes

    domain_db.commit()
    domain_db.refresh(ex)
    record_platform_exercise_delta(platform_db, user.id, storage_mode, count_delta=1, bytes_delta=512)
    return exercise_to_out(ex)


async def generate_daily_recommendations(
    platform_db: Session,
    domain_db: Session,
    user: User,
    *,
    source_org_id: int | None = None,
) -> dict[str, Any]:
    """Suggestions for the rest of today from the profile, targets and what's been logged."""
    assert_and_increment_llm_call(platform_db, user, org_id=source_org_id, credits=5)
    daily = compute_daily_summary(domain_db, user)
    profile = get_or_create_profile(domain_db, user.id)
    system_prompt = (
        "You are a nutrition and exercise coach. Return ONLY JSON with keys: "
        "summary, meal_suggestions (array of strings), exercise_suggestion (string), disclaimer (string)."
    )
    user_prompt = (
        f"Goal: {profile.goal_type}, diet_type: {profile.diet_type}, allergies: {profile.allergies_json}. "
        f"Today summary: {daily.model_dump_json()}"
    )
    raw_resp = await _call_openai_compat(
        [{"role": "system", "content": system_prompt}, {"role": "user", "content": user_prompt}]
    )
    content = _strip_code_fences(raw_resp["choices"][0]["message"]["content"])
    try:
        return json.loads(content)
    except json.JSONDecodeError as exc:
        raise VhealthError(503, "llm_invalid_json", "Failed to parse recommendations JSON") from exc


async def generate_plan(
    platform_db: Session,
    domain_db: Session,
    user: User,
    *,
    kind: Literal["meals", "health"],
    days: int,
    focus: str | None,
    source_org_id: int | None = None,
) -> dict[str, Any]:
    """A meal or health plan for ``days`` days with an optional focus."""
    assert_and_increment_llm_call(
        platform_db,
        user,
        org_id=source_org_id,
        credits=15 if kind == "meals" else 25,
    )
    profile = get_or_create_profile(domain_db, user.id)
    system_prompt = (
        f"Generate a {days}-day {kind} plan respecting diet_type and allergies. "
        "Return ONLY JSON with keys: plan_type, days_count, days (list of daily plans), notes."
    )
    user_prompt = (
        f"Diet: {profile.diet_type}, allergies: {profile.allergies_json}, goal: {profile.goal_type}, "
        f"targets kcal={profile.daily_calorie_target_kcal}, protein_g={profile.daily_protein_target_g}. "
        f"Focus: {focus or 'balanced'}"
    )
    raw_resp = await _call_openai_compat(
        [{"role": "system", "content": system_prompt}, {"role": "user", "content": user_prompt}]
    )
    content = _strip_code_fences(raw_resp["choices"][0]["message"]["content"])
    try:
        return json.loads(content)
    except json.JSONDecodeError as exc:
        raise VhealthError(503, "llm_invalid_json", "Failed to parse generated plan JSON") from exc
