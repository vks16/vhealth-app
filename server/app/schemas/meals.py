"""Requests and responses for meals (/meals) and the daily summary returned after each write."""
from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field


class MealItemInput(BaseModel):
    """One food in a structured meal: name, portion, grams and nutrients (or a catalog food id)."""
    cleaned_food_name: str = Field(min_length=1, max_length=200)
    portion_text: str | None = Field(default=None, max_length=200)
    estimated_grams: float | None = Field(default=None, ge=0, le=50000)
    catalog_food_id: int | None = None
    calories_kcal: float = Field(ge=0, le=50000)
    protein_g: float = Field(default=0.0, ge=0, le=5000)
    carbs_g: float = Field(default=0.0, ge=0, le=5000)
    fat_g: float = Field(default=0.0, ge=0, le=5000)
    fiber_g: float = Field(default=0.0, ge=0, le=2000)
    micronutrients: dict[str, Any] = Field(default_factory=dict)
    coaching_note: str | None = Field(default=None, max_length=1000)


class MealStructuredCreate(BaseModel):
    """Log a meal as a list of items (Free tier)."""
    eaten_at: datetime | None = None
    meal_category: Literal["breakfast", "lunch", "dinner", "snack", "other"] | None = None
    external_id: str | None = Field(default=None, max_length=128)
    note: str | None = Field(default=None, max_length=2000)
    items: list[MealItemInput] = Field(min_length=1, max_length=100)


class MealNutrientsCreate(BaseModel):
    """Log a meal as total nutrients only (no item breakdown)."""
    eaten_at: datetime | None = None
    meal_category: Literal["breakfast", "lunch", "dinner", "snack", "other"] | None = None
    external_id: str | None = Field(default=None, max_length=128)
    label: str | None = Field(default="Direct nutrient entry", max_length=200)
    calories_kcal: float = Field(ge=0, le=50000)
    protein_g: float = Field(default=0.0, ge=0, le=5000)
    carbs_g: float = Field(default=0.0, ge=0, le=5000)
    fat_g: float = Field(default=0.0, ge=0, le=5000)
    fiber_g: float = Field(default=0.0, ge=0, le=2000)
    micronutrients: dict[str, Any] = Field(default_factory=dict)


class MealLogTextCreate(BaseModel):
    """Log a meal from free text (parsed by the server AI on Premium)."""
    text: str = Field(min_length=1, max_length=4000)
    eaten_at: datetime | None = None


class MealLogPatch(BaseModel):
    """Edit a meal's time, category or text."""
    eaten_at: datetime | None = None
    meal_category: Literal["breakfast", "lunch", "dinner", "snack", "other"] | None = None
    raw_input_text: str | None = Field(default=None, max_length=4000)


class MealItemPatch(BaseModel):
    """Edit one item of a meal."""
    cleaned_food_name: str | None = Field(default=None, min_length=1, max_length=200)
    portion_text: str | None = Field(default=None, max_length=200)
    estimated_grams: float | None = Field(default=None, ge=0, le=50000)
    calories_kcal: float | None = Field(default=None, ge=0, le=50000)
    protein_g: float | None = Field(default=None, ge=0, le=5000)
    carbs_g: float | None = Field(default=None, ge=0, le=5000)
    fat_g: float | None = Field(default=None, ge=0, le=5000)
    fiber_g: float | None = Field(default=None, ge=0, le=2000)
    micronutrients: dict[str, Any] | None = None
    coaching_note: str | None = Field(default=None, max_length=1000)


class MealItemOut(BaseModel):
    """One food in a meal as the API returns it."""
    id: int
    cleaned_food_name: str
    portion_text: str | None = None
    estimated_grams: float | None = None
    catalog_food_id: int | None = None
    calories_kcal: float
    protein_g: float
    carbs_g: float
    fat_g: float
    fiber_g: float
    micronutrients: dict[str, Any] = Field(default_factory=dict)
    coaching_note: str | None = None
    is_verified: bool


class MealLogOut(BaseModel):
    """A meal with its items."""
    id: int
    entry_source: str
    client_channel: str
    external_id: str | None = None
    raw_input_text: str | None = None
    eaten_at: datetime
    meal_category: str | None = None
    parse_status: str
    items: list[MealItemOut]
    created_at: datetime
    updated_at: datetime


class DailyIntakeOut(BaseModel):
    """What was eaten in a day (calories and macros)."""
    calories_kcal: float
    protein_g: float
    carbs_g: float
    fat_g: float
    fiber_g: float


class DailyOutflowOut(BaseModel):
    """What was burned in a day (calories, minutes)."""
    calories_burned_kcal: float
    duration_minutes: float


class NutritionTargetsOut(BaseModel):
    """The user's daily targets."""
    calories_kcal: float | None = None
    protein_g: float | None = None
    carbs_g: float | None = None
    fat_g: float | None = None
    fiber_g: float | None = None


class DailySummaryOut(BaseModel):
    """A day's intake, outflow, net calories, targets and what's left, in the user's timezone."""
    date: str
    timezone: str
    intake: DailyIntakeOut
    outflow: DailyOutflowOut
    net_calories_kcal: float
    targets: NutritionTargetsOut
    remaining: NutritionTargetsOut


class MealWriteResponse(BaseModel):
    """The meal just written plus the updated daily summary."""
    meal: MealLogOut
    daily: DailySummaryOut
