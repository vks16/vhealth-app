"""Usage metering for organizations: counters per period, monthly active users, AI usage, storage and closed periods."""
from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import (
    BigInteger,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


def _utcnow() -> datetime:
    """Current UTC time; the default for created/updated columns."""
    return datetime.now(timezone.utc)


class UsageCounter(Base):
    """How much of a meter (API requests, MCP calls, AI credits, ...) an org/app/user used in a day or month."""
    __tablename__ = "usage_counters"
    __table_args__ = (
        UniqueConstraint("org_id", "app_id", "user_id", "meter", "period_type", "period_start", name="uq_usage_counter"),
        Index("ix_usage_counters_org", "org_id"),
        Index("ix_usage_counters_period", "period_type", "period_start"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    org_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=True
    )
    app_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("developer_apps.id", ondelete="CASCADE"), nullable=True
    )
    user_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=True
    )
    meter: Mapped[str] = mapped_column(String(32), nullable=False)
    period_type: Mapped[str] = mapped_column(String(8), nullable=False, default="month")
    period_start: Mapped[str] = mapped_column(String(10), nullable=False)
    quantity: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow
    )


class MauMonthly(Base):
    """One row per user active in an app in a month, to count monthly active users."""
    __tablename__ = "mau_monthly"
    __table_args__ = (
        UniqueConstraint("org_id", "month", "user_id", name="uq_mau_monthly"),
        Index("ix_mau_monthly_org", "org_id"),
        Index("ix_mau_monthly_month", "month"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    org_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    app_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("developer_apps.id", ondelete="SET NULL"), nullable=True
    )
    month: Mapped[str] = mapped_column(String(7), nullable=False)
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)


class AiUsageRecord(Base):
    """One AI call: model, tokens, cost and credits charged."""
    __tablename__ = "ai_usage_records"
    __table_args__ = (
        Index("ix_ai_usage_org", "org_id"),
        Index("ix_ai_usage_created", "created_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    org_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=True
    )
    app_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("developer_apps.id", ondelete="SET NULL"), nullable=True
    )
    user_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    action: Mapped[str] = mapped_column(String(64), nullable=False)
    model: Mapped[str | None] = mapped_column(String(128), nullable=True)
    input_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    cached_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    cost_micros: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    credits: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    request_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)


class StorageUsageDaily(Base):
    """Bytes stored per organization (and app) per day."""
    __tablename__ = "storage_usage_daily"
    __table_args__ = (
        UniqueConstraint("org_id", "user_id", "source_app_id", "date", name="uq_storage_usage"),
        Index("ix_storage_usage_org", "org_id"),
        Index("ix_storage_usage_date", "date"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    org_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=True
    )
    user_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=True
    )
    source_app_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("developer_apps.id", ondelete="SET NULL"), nullable=True
    )
    date: Mapped[str] = mapped_column(String(10), nullable=False)
    bytes: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    measured_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)


class UsagePeriod(Base):
    """A closed billing period's included, used and overage quantities per meter."""
    __tablename__ = "usage_periods"
    __table_args__ = (
        UniqueConstraint("org_id", "meter", "period_start", name="uq_usage_period"),
        Index("ix_usage_periods_org", "org_id"),
        Index("ix_usage_periods_period", "period_start"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    org_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    meter: Mapped[str] = mapped_column(String(32), nullable=False)
    period_start: Mapped[str] = mapped_column(String(10), nullable=False)
    period_end: Mapped[str] = mapped_column(String(10), nullable=False)
    included_quantity: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    used_quantity: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    overage_quantity: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    overage_amount: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    currency: Mapped[str] = mapped_column(String(8), nullable=False, default="usd")
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="open")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)