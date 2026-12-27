"""Requests and responses for body metrics, habits, usage, the dashboard, the food catalog and plan generation."""
from __future__ import annotations

from datetime import datetime
from typing import Any, Generic, TypeVar

from pydantic import BaseModel, Field

T = TypeVar("T")


class PaginatedResponse(BaseModel, Generic[T]):
    """A page of results with the total count."""
    items: list[T]
    total: int
    limit: int
    offset: int


class BodyMetricCreate(BaseModel):
    """Log a body measurement; optionally copy the weight to the nutrition profile."""
    weight_kg: float = Field(gt=0, le=500)
    body_fat_pct: float | None = Field(default=None, ge=0, le=100)
    waist_cm: float | None = Field(default=None, gt=0, le=400)
    recorded_at: datetime | None = None
    notes: str | None = Field(default=None, max_length=1000)
    sync_profile_weight: bool = True


class BodyMetricOut(BaseModel):
    """A body measurement as the API returns it."""
    id: int
    recorded_at: datetime
    weight_kg: float
    body_fat_pct: float | None = None
    waist_cm: float | None = None
    notes: str | None = None
    created_at: datetime


class HabitCreate(BaseModel):
    """Log a habit value (e.g. water 2 l)."""
    habit_key: str = Field(min_length=1, max_length=64)
    value: float
    unit: str | None = Field(default=None, max_length=32)
    logged_at: datetime | None = None
    notes: str | None = Field(default=None, max_length=1000)


class HabitOut(BaseModel):
    """A habit value as the API returns it."""
    id: int
    habit_key: str
    value: float
    unit: str | None = None
    logged_at: datetime
    notes: str | None = None
    created_at: datetime


class UsageMetersOut(BaseModel):
    """Limits come from the user's plan; None means unlimited."""
    logs_count: int
    logs_limit: int | None
    storage_bytes_est: int
    storage_bytes_limit: int | None
    rest_requests_day_limit: int | None
    mcp_calls_month: int
    mcp_calls_month_limit: int | None
    mcp_calls_month_key: str
    llm_parses_month: int
    llm_parses_month_limit: int | None
    llm_parses_month_key: str


class UsageOut(BaseModel):
    """The caller's plan tier, storage mode and usage against limits."""
    plan_tier: str
    storage_mode: str
    meters: UsageMetersOut


class DashboardPeriodOut(BaseModel):
    """The date range and bucket size a dashboard covers."""
    start_date: str
    end_date: str
    timezone: str
    granularity: str


class DashboardTotalsOut(BaseModel):
    """Totals across the dashboard period."""
    intake_calories_kcal: float
    outflow_calories_kcal: float
    net_calories_kcal: float
    protein_g: float
    carbs_g: float
    fat_g: float
    fiber_g: float
    exercise_minutes: float


class DashboardAveragesOut(BaseModel):
    """Daily averages across the dashboard period."""
    intake_calories_kcal: float
    outflow_calories_kcal: float
    net_calories_kcal: float
    protein_g: float
    carbs_g: float
    fat_g: float
    fiber_g: float
    exercise_minutes: float


class DashboardSummaryOut(BaseModel):
    """Headline numbers for the period: days logged, totals, averages, targets."""
    days_in_range: int
    days_with_intake: int
    days_with_outflow: int
    totals: DashboardTotalsOut
    daily_averages: DashboardAveragesOut
    targets: dict[str, float | None]


class DashboardBucketIntakeOut(BaseModel):
    """Intake in one time bucket."""
    calories_kcal: float
    protein_g: float
    carbs_g: float
    fat_g: float
    fiber_g: float
    meal_count: int


class DashboardBucketOutflowOut(BaseModel):
    """Exercise in one time bucket."""
    calories_burned_kcal: float
    duration_minutes: float
    exercise_count: int


class DashboardSeriesPointOut(BaseModel):
    """One point of the dashboard chart (a day, week or month)."""
    bucket_start: str
    bucket_end: str
    label: str
    intake: DashboardBucketIntakeOut
    outflow: DashboardBucketOutflowOut
    net_calories_kcal: float


class DashboardBreakdownsOut(BaseModel):
    """Intake by meal category and exercise by activity type."""
    intake_by_meal_category: dict[str, dict[str, float | int]]
    outflow_by_activity_type: dict[str, dict[str, float | int]]


class DashboardBodyMetricsOut(BaseModel):
    """Latest weight, its change and the weight points in the period."""
    latest_weight_kg: float | None = None
    weight_delta_kg: float | None = None
    points: list[BodyMetricOut]


class DashboardOut(BaseModel):
    """The whole dashboard response."""
    period: DashboardPeriodOut
    summary: DashboardSummaryOut | None = None
    series: list[DashboardSeriesPointOut] | None = None
    breakdowns: DashboardBreakdownsOut | None = None
    body_metrics: DashboardBodyMetricsOut | None = None


class CatalogFoodCreate(BaseModel):
    """Add a food to the shared catalog (admin)."""
    canonical_name: str = Field(min_length=1, max_length=200)
    aliases: list[str] = Field(default_factory=list)
    default_serving_unit: str | None = Field(default=None, max_length=64)
    default_serving_grams: float | None = Field(default=None, gt=0)
    calories_per_100g: float = Field(ge=0)
    protein_per_100g: float = Field(ge=0)
    carbs_per_100g: float = Field(ge=0)
    fat_per_100g: float = Field(ge=0)
    fiber_per_100g: float = Field(default=0.0, ge=0)
    micronutrients: dict[str, Any] = Field(default_factory=dict)
    verification_status: str = "seed"


class CatalogFoodPatch(BaseModel):
    """Edit a catalog food or mark it verified (admin)."""
    aliases: list[str] | None = None
    default_serving_unit: str | None = None
    default_serving_grams: float | None = Field(default=None, gt=0)
    calories_per_100g: float | None = Field(default=None, ge=0)
    protein_per_100g: float | None = Field(default=None, ge=0)
    carbs_per_100g: float | None = Field(default=None, ge=0)
    fat_per_100g: float | None = Field(default=None, ge=0)
    fiber_per_100g: float | None = Field(default=None, ge=0)
    micronutrients: dict[str, Any] | None = None
    verification_status: str | None = None


class CatalogFoodOut(BaseModel):
    """A catalog food as the API returns it."""
    id: int
    canonical_name: str
    aliases: list[str]
    default_serving_unit: str | None = None
    default_serving_grams: float | None = None
    calories_per_100g: float
    protein_per_100g: float
    carbs_per_100g: float
    fat_per_100g: float
    fiber_per_100g: float
    micronutrients: dict[str, Any]
    verification_status: str
    created_at: datetime
    updated_at: datetime


class VerifyMealItemRequest(BaseModel):
    """Confirm or correct an AI-estimated meal item; optionally add it to the catalog."""
    calories_kcal: float = Field(ge=0, le=50000)
    protein_g: float = Field(default=0.0, ge=0, le=5000)
    carbs_g: float = Field(default=0.0, ge=0, le=5000)
    fat_g: float = Field(default=0.0, ge=0, le=5000)
    fiber_g: float = Field(default=0.0, ge=0, le=2000)
    promote_to_catalog: bool = False


class VerifyExerciseRequest(BaseModel):
    """Confirm or correct an AI-estimated calories-burned value."""
    calories_burned_kcal: float = Field(ge=0, le=50000)


class UnifiedLogTextRequest(BaseModel):
    """Free text that may be a meal or a workout; the server works out which."""
    text: str = Field(min_length=1, max_length=4000)
    occurred_at: datetime | None = None


class PlanGenerateRequest(BaseModel):
    """Ask for a generated meal/exercise plan for a number of days."""
    days: int = Field(default=7, ge=1, le=30)
    focus: str | None = Field(default=None, max_length=500)
