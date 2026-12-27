"""Requests and responses for exercise logs (/exercises)."""
from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

ActivityType = Literal["cardio", "strength", "mobility", "sport", "daily_activity", "other"]


class ExerciseCreate(BaseModel):
    """Log a workout with structured fields."""
    performed_at: datetime | None = None
    activity_type: ActivityType = "other"
    activity_name: str = Field(min_length=1, max_length=200)
    duration_minutes: float | None = Field(default=None, ge=0, le=10080)
    distance_km: float | None = Field(default=None, ge=0, le=10000)
    calories_burned_kcal: float = Field(ge=0, le=50000)
    external_id: str | None = Field(default=None, max_length=128)
    notes: str | None = Field(default=None, max_length=2000)


class ExerciseLogTextCreate(BaseModel):
    """Log a workout from free text (parsed by the server AI on Premium)."""
    text: str = Field(min_length=1, max_length=2000)
    performed_at: datetime | None = None


class ExercisePatch(BaseModel):
    """Edit fields of a logged workout."""
    performed_at: datetime | None = None
    activity_type: ActivityType | None = None
    activity_name: str | None = Field(default=None, min_length=1, max_length=200)
    duration_minutes: float | None = Field(default=None, ge=0, le=10080)
    distance_km: float | None = Field(default=None, ge=0, le=10000)
    calories_burned_kcal: float | None = Field(default=None, ge=0, le=50000)
    notes: str | None = Field(default=None, max_length=2000)


class ExerciseOut(BaseModel):
    """A logged workout as the API returns it."""
    id: int
    entry_source: str
    client_channel: str
    external_id: str | None = None
    raw_input_text: str | None = None
    performed_at: datetime
    activity_type: str
    activity_name: str
    duration_minutes: float | None = None
    distance_km: float | None = None
    calories_burned_kcal: float
    parse_status: str
    notes: str | None = None
    is_verified: bool
    created_at: datetime
    updated_at: datetime
