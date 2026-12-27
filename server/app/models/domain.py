"""Health data tables (meals, exercise, body metrics, habits, nutrition profile, food catalog).

These live in the platform database, or in the customer's own database for remote_sql storage
(``build_byo_domain_metadata``); ``source_app_id``/``source_org_id`` record which app wrote a row.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    JSON,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base


def _utcnow() -> datetime:
    """Current UTC time; the default for created/updated columns."""
    return datetime.now(timezone.utc)


class UserNutritionProfile(Base):
    """A user's body and goals (age, weight, targets, diet, allergies) that recommendations use."""
    __tablename__ = "user_nutrition_profiles"
    __table_args__ = (
        CheckConstraint(
            "sex IS NULL OR sex IN ('male','female','other','unspecified')",
            name="ck_profile_sex",
        ),
        CheckConstraint(
            "goal_type IS NULL OR goal_type IN ('weight_gain','maintenance','fat_loss')",
            name="ck_profile_goal_type",
        ),
        CheckConstraint(
            "activity_level IS NULL OR activity_level IN ('sedentary','light','moderate','active','athlete')",
            name="ck_profile_activity_level",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), unique=True, nullable=False
    )
    age: Mapped[int | None] = mapped_column(Integer, nullable=True)
    sex: Mapped[str | None] = mapped_column(String(32), nullable=True)
    height_cm: Mapped[float | None] = mapped_column(Float, nullable=True)
    current_weight_kg: Mapped[float | None] = mapped_column(Float, nullable=True)
    target_weight_kg: Mapped[float | None] = mapped_column(Float, nullable=True)
    goal_type: Mapped[str | None] = mapped_column(String(32), nullable=True)
    activity_level: Mapped[str | None] = mapped_column(String(32), nullable=True)
    diet_type: Mapped[str | None] = mapped_column(String(32), nullable=True)
    allergies_json: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    daily_calorie_target_kcal: Mapped[float | None] = mapped_column(Float, nullable=True)
    daily_protein_target_g: Mapped[float | None] = mapped_column(Float, nullable=True)
    daily_carbs_target_g: Mapped[float | None] = mapped_column(Float, nullable=True)
    daily_fat_target_g: Mapped[float | None] = mapped_column(Float, nullable=True)
    daily_fiber_target_g: Mapped[float | None] = mapped_column(Float, nullable=True)
    clinical_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow
    )


class FoodNutritionCatalog(Base):
    """Shared food reference: nutrients per 100 g, aliases and a default serving, used to resolve meal items."""
    __tablename__ = "food_nutrition_catalog"
    __table_args__ = (
        CheckConstraint(
            "verification_status IN ('seed','llm_inferred','human_verified')",
            name="ck_catalog_verification_status",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    canonical_name: Mapped[str] = mapped_column(String(200), unique=True, nullable=False, index=True)
    aliases_json: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    default_serving_unit: Mapped[str | None] = mapped_column(String(64), nullable=True)
    default_serving_grams: Mapped[float | None] = mapped_column(Float, nullable=True)
    calories_per_100g: Mapped[float] = mapped_column(Float, nullable=False)
    protein_per_100g: Mapped[float] = mapped_column(Float, nullable=False)
    carbs_per_100g: Mapped[float] = mapped_column(Float, nullable=False)
    fat_per_100g: Mapped[float] = mapped_column(Float, nullable=False)
    fiber_per_100g: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    micronutrients_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    verification_status: Mapped[str] = mapped_column(String(32), nullable=False, default="seed")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow
    )


class MealLog(Base):
    """One meal: when it was eaten, its category, the raw text it came from and how it was parsed."""
    __tablename__ = "meal_logs"
    __table_args__ = (
        CheckConstraint("entry_source IN ('llm','structured','nutrients_only')", name="ck_meal_entry_source"),
        CheckConstraint("client_channel IN ('api','mcp')", name="ck_meal_client_channel"),
        CheckConstraint(
            "parse_status IN ('pending','parsed','manual','failed','verified')",
            name="ck_meal_parse_status",
        ),
        UniqueConstraint("user_id", "external_id", name="uq_meal_logs_user_external_id"),
        Index("ix_meal_logs_user_eaten_at", "user_id", "eaten_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    entry_source: Mapped[str] = mapped_column(String(24), nullable=False, default="structured")
    client_channel: Mapped[str] = mapped_column(String(16), nullable=False, default="api")
    external_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    raw_input_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    eaten_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    meal_category: Mapped[str | None] = mapped_column(String(32), nullable=True)
    llm_provider: Mapped[str | None] = mapped_column(String(64), nullable=True)
    llm_model: Mapped[str | None] = mapped_column(String(128), nullable=True)
    llm_raw_response_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    parse_status: Mapped[str] = mapped_column(String(32), nullable=False, default="manual")
    source_app_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    source_org_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow
    )

    items: Mapped[list[MealItem]] = relationship(
        back_populates="meal_log", cascade="all, delete-orphan", order_by="MealItem.id"
    )


class MealItem(Base):
    """One food in a meal, with portion and nutrients (entered by hand or estimated)."""
    __tablename__ = "meal_items"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    meal_log_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("meal_logs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    catalog_food_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("food_nutrition_catalog.id", ondelete="SET NULL"), nullable=True
    )
    cleaned_food_name: Mapped[str] = mapped_column(String(200), nullable=False)
    portion_text: Mapped[str | None] = mapped_column(String(200), nullable=True)
    estimated_grams: Mapped[float | None] = mapped_column(Float, nullable=True)

    manual_calories_kcal: Mapped[float | None] = mapped_column(Float, nullable=True)
    manual_protein_g: Mapped[float | None] = mapped_column(Float, nullable=True)
    manual_carbs_g: Mapped[float | None] = mapped_column(Float, nullable=True)
    manual_fat_g: Mapped[float | None] = mapped_column(Float, nullable=True)
    manual_fiber_g: Mapped[float | None] = mapped_column(Float, nullable=True)

    llm_calories_kcal: Mapped[float | None] = mapped_column(Float, nullable=True)
    llm_protein_g: Mapped[float | None] = mapped_column(Float, nullable=True)
    llm_carbs_g: Mapped[float | None] = mapped_column(Float, nullable=True)
    llm_fat_g: Mapped[float | None] = mapped_column(Float, nullable=True)
    llm_fiber_g: Mapped[float | None] = mapped_column(Float, nullable=True)

    verified_calories_kcal: Mapped[float | None] = mapped_column(Float, nullable=True)
    verified_protein_g: Mapped[float | None] = mapped_column(Float, nullable=True)
    verified_carbs_g: Mapped[float | None] = mapped_column(Float, nullable=True)
    verified_fat_g: Mapped[float | None] = mapped_column(Float, nullable=True)
    verified_fiber_g: Mapped[float | None] = mapped_column(Float, nullable=True)

    is_verified: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    verified_by_user_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    micronutrients_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    coaching_note: Mapped[str | None] = mapped_column(Text, nullable=True)

    meal_log: Mapped[MealLog] = relationship(back_populates="items")


class ExerciseLog(Base):
    """One workout: activity, duration, distance and calories burned."""
    __tablename__ = "exercise_logs"
    __table_args__ = (
        CheckConstraint("entry_source IN ('llm','structured')", name="ck_exercise_entry_source"),
        CheckConstraint("client_channel IN ('api','mcp')", name="ck_exercise_client_channel"),
        CheckConstraint(
            "activity_type IN ('cardio','strength','mobility','sport','daily_activity','other')",
            name="ck_exercise_activity_type",
        ),
        CheckConstraint(
            "parse_status IN ('pending','parsed','manual','failed','verified')",
            name="ck_exercise_parse_status",
        ),
        UniqueConstraint("user_id", "external_id", name="uq_exercise_logs_user_external_id"),
        Index("ix_exercise_logs_user_performed_at", "user_id", "performed_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    entry_source: Mapped[str] = mapped_column(String(24), nullable=False, default="structured")
    client_channel: Mapped[str] = mapped_column(String(16), nullable=False, default="api")
    external_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    raw_input_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    performed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    activity_type: Mapped[str] = mapped_column(String(32), nullable=False, default="other")
    activity_name: Mapped[str] = mapped_column(String(200), nullable=False)
    duration_minutes: Mapped[float | None] = mapped_column(Float, nullable=True)
    distance_km: Mapped[float | None] = mapped_column(Float, nullable=True)
    manual_calories_burned_kcal: Mapped[float | None] = mapped_column(Float, nullable=True)
    llm_provider: Mapped[str | None] = mapped_column(String(64), nullable=True)
    llm_model: Mapped[str | None] = mapped_column(String(128), nullable=True)
    llm_raw_response_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    llm_calories_burned_kcal: Mapped[float | None] = mapped_column(Float, nullable=True)
    verified_calories_burned_kcal: Mapped[float | None] = mapped_column(Float, nullable=True)
    is_verified: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    verified_by_user_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    parse_status: Mapped[str] = mapped_column(String(32), nullable=False, default="manual")
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    source_app_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    source_org_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow
    )


class BodyMetricLog(Base):
    """A body measurement at a point in time (weight, body fat, waist)."""
    __tablename__ = "body_metric_logs"
    __table_args__ = (Index("ix_body_metric_logs_user_recorded_at", "user_id", "recorded_at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    weight_kg: Mapped[float] = mapped_column(Float, nullable=False)
    body_fat_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    waist_cm: Mapped[float | None] = mapped_column(Float, nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    source_app_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    source_org_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)


class HabitLog(Base):
    """A tracked habit value (water, sleep, steps, ...) at a point in time."""
    __tablename__ = "habit_logs"
    __table_args__ = (Index("ix_habit_logs_user_logged_at", "user_id", "logged_at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    habit_key: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    value: Mapped[float] = mapped_column(Float, nullable=False)
    unit: Mapped[str | None] = mapped_column(String(32), nullable=True)
    logged_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    source_app_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    source_org_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)
