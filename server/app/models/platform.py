"""Core account tables: users, storage settings, usage meters, tokens and idempotency records."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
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


class User(Base):
    """A person with an account. ``is_admin`` opens the admin site; ``plan_tier`` is the personal plan for direct API use."""
    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint("unit_system IN ('metric','imperial')", name="ck_users_unit_system"),
        CheckConstraint("plan_tier IN ('free','capacity','premium')", name="ck_users_plan_tier"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    email: Mapped[str] = mapped_column(String(320), unique=True, nullable=False, index=True)
    password_hash: Mapped[str | None] = mapped_column(String(255), nullable=True)
    full_name: Mapped[str] = mapped_column(String(200), nullable=False)
    timezone: Mapped[str] = mapped_column(String(64), nullable=False, default="UTC")
    unit_system: Mapped[str] = mapped_column(String(16), nullable=False, default="metric")
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    is_admin: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    plan_tier: Mapped[str] = mapped_column(String(16), nullable=False, default="free")
    brand_display_name: Mapped[str | None] = mapped_column(String(200), nullable=True)
    brand_logo_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    brand_primary_color: Mapped[str | None] = mapped_column(String(32), nullable=True)
    email_verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="active")
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    terms_version: Mapped[str | None] = mapped_column(String(32), nullable=True)
    privacy_version: Mapped[str | None] = mapped_column(String(32), nullable=True)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow
    )

    storage_settings: Mapped[UserStorageSettings | None] = relationship(
        back_populates="user", uselist=False, cascade="all, delete-orphan"
    )
    usage_meter: Mapped[UsageMeter | None] = relationship(
        back_populates="user", uselist=False, cascade="all, delete-orphan"
    )


class UserStorageSettings(Base):
    """Where a user's health data lives: the platform database, or their own database (remote_sql, encrypted URL)."""
    __tablename__ = "user_storage_settings"
    __table_args__ = (
        CheckConstraint(
            "storage_mode IN ('platform','remote_sql')",
            name="ck_storage_mode",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), unique=True, nullable=False
    )
    storage_mode: Mapped[str] = mapped_column(String(32), nullable=False, default="platform")
    remote_database_url_encrypted: Mapped[str | None] = mapped_column(Text, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow
    )

    user: Mapped[User] = relationship(back_populates="storage_settings")


class UsageMeter(Base):
    """Per-user counters for personal-plan limits (meal/exercise logs, storage estimate, monthly MCP and AI use)."""
    __tablename__ = "usage_meters"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), unique=True, nullable=False
    )
    meal_logs_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    exercise_logs_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    storage_bytes_est: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    mcp_calls_month: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    mcp_calls_month_key: Mapped[str] = mapped_column(
        String(7), nullable=False, default=lambda: _utcnow().strftime("%Y-%m")
    )
    llm_parses_month: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    llm_parses_month_key: Mapped[str] = mapped_column(
        String(7), nullable=False, default=lambda: _utcnow().strftime("%Y-%m")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow
    )

    user: Mapped[User] = relationship(back_populates="usage_meter")


class RefreshToken(Base):
    """Legacy refresh token table (sessions now use user_sessions)."""
    __tablename__ = "refresh_tokens"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    token_hash: Mapped[str] = mapped_column(String(128), unique=True, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)


class PersonalAccessToken(Base):
    """A long-lived API token a user creates for scripts (shown once, stored as a hash)."""
    __tablename__ = "personal_access_tokens"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    token_prefix: Mapped[str] = mapped_column(String(16), nullable=False)
    token_hash: Mapped[str] = mapped_column(String(128), unique=True, nullable=False)
    scopes_json: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)


class IdempotencyRecord(Base):
    """The stored response for an Idempotency-Key, so a retried write returns the same result."""
    __tablename__ = "idempotency_records"
    __table_args__ = (
        UniqueConstraint("user_id", "method", "path", "idempotency_key", name="uq_idempotency_scope"),
        Index("ix_idempotency_user_created", "user_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    method: Mapped[str] = mapped_column(String(10), nullable=False)
    path: Mapped[str] = mapped_column(String(160), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(128), nullable=False)
    request_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    status_code: Mapped[int] = mapped_column(Integer, nullable=False)
    response_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)
