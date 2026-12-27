"""Requests and responses for the nutrition profile, storage settings and personal branding (/profile, /settings)."""
from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field


class NutritionProfileOut(BaseModel):
    """The user's nutrition profile and targets."""
    age: int | None = None
    sex: str | None = None
    height_cm: float | None = None
    current_weight_kg: float | None = None
    target_weight_kg: float | None = None
    goal_type: str | None = None
    activity_level: str | None = None
    diet_type: str | None = None
    allergies: list[str] = Field(default_factory=list)
    daily_calorie_target_kcal: float | None = None
    daily_protein_target_g: float | None = None
    daily_carbs_target_g: float | None = None
    daily_fat_target_g: float | None = None
    daily_fiber_target_g: float | None = None
    clinical_notes: str | None = None
    updated_at: datetime


class NutritionProfilePatch(BaseModel):
    """Edit the nutrition profile; targets are recalculated unless set explicitly."""
    age: int | None = Field(default=None, ge=1, le=130)
    sex: Literal["male", "female", "other", "unspecified"] | None = None
    height_cm: float | None = Field(default=None, gt=0, le=300)
    current_weight_kg: float | None = Field(default=None, gt=0, le=500)
    target_weight_kg: float | None = Field(default=None, gt=0, le=500)
    goal_type: Literal["weight_gain", "maintenance", "fat_loss"] | None = None
    activity_level: Literal["sedentary", "light", "moderate", "active", "athlete"] | None = None
    diet_type: str | None = Field(default=None, max_length=32)
    allergies: list[str] | None = None
    daily_calorie_target_kcal: float | None = Field(default=None, ge=0, le=20000)
    daily_protein_target_g: float | None = Field(default=None, ge=0, le=2000)
    daily_carbs_target_g: float | None = Field(default=None, ge=0, le=3000)
    daily_fat_target_g: float | None = Field(default=None, ge=0, le=1000)
    daily_fiber_target_g: float | None = Field(default=None, ge=0, le=500)
    clinical_notes: str | None = Field(default=None, max_length=4000)


class StorageSettingsOut(BaseModel):
    """Where the user's data lives (never the database URL itself)."""
    storage_mode: str
    remote_sql_configured: bool
    updated_at: datetime


class StorageSettingsPut(BaseModel):
    """Switch storage mode; remote_sql needs a database URL (checked for safety)."""
    storage_mode: Literal["platform", "remote_sql"]
    remote_database_url: str | None = Field(default=None, max_length=2048)


class BrandingPut(BaseModel):
    """Personal branding for the hosted pages (name, logo, colour)."""
    brand_display_name: str | None = Field(default=None, max_length=200)
    brand_logo_url: str | None = Field(default=None, max_length=500)
    brand_primary_color: str | None = Field(default=None, max_length=32)
