"""Plans, versions, prices, pricing publications and coupons."""
from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    JSON,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


def _utcnow() -> datetime:
    """Current UTC time; the default for created/updated columns."""
    return datetime.now(timezone.utc)


class Plan(Base):
    """A plan customers can buy (code, name, audience developer/personal, status, public/private)."""
    __tablename__ = "plans"
    __table_args__ = (
        UniqueConstraint("code", name="uq_plans_code"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    code: Mapped[str] = mapped_column(String(32), nullable=False)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    audience: Mapped[str] = mapped_column(String(16), nullable=False, default="developer")
    # draft (never published) | active (sold) | inactive (not sold; existing subscribers unaffected)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="draft")
    # public: on the pricing page; private: sold only to allowed_emails_json
    visibility: Mapped[str] = mapped_column(String(16), nullable=False, default="public", server_default="public")
    allowed_emails_json: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list, server_default=text("'[]'"))
    current_version_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("plan_versions.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow
    )


class PlanVersion(Base):
    """A versioned set of limits, features and trial days. Locked once anyone subscribes; changes make a new version."""
    __tablename__ = "plan_versions"
    __table_args__ = (
        UniqueConstraint("plan_id", "version", name="uq_plan_version"),
        Index("ix_plan_versions_plan", "plan_id"),
        Index("ix_plan_versions_status", "status"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    plan_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("plans.id", ondelete="CASCADE"), nullable=False
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="draft")
    limits_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    features_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    trial_days: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    effective_from: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    published_by: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)


class PlanPrice(Base):
    """A version's price for one currency and interval, in minor units (INR includes GST)."""
    __tablename__ = "plan_prices"
    __table_args__ = (
        UniqueConstraint("plan_version_id", "provider", "currency", "interval", name="uq_plan_price"),
        Index("ix_plan_prices_version", "plan_version_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    plan_version_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("plan_versions.id", ondelete="CASCADE"), nullable=False
    )
    provider: Mapped[str] = mapped_column(String(16), nullable=False, default="manual")
    currency: Mapped[str] = mapped_column(String(8), nullable=False, default="usd")
    interval: Mapped[str] = mapped_column(String(8), nullable=False, default="month")
    unit_amount: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    provider_price_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)


class PricingPublication(Base):
    """A published snapshot of active public plans, served by /public/pricing to the website and console."""
    __tablename__ = "pricing_publications"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    snapshot_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    hash: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="published")
    published_by: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    published_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)


class Coupon(Base):
    """A discount code customers type; its rules live on the current CouponVersion."""
    __tablename__ = "coupons"
    __table_args__ = (
        UniqueConstraint("code", name="uq_coupons_code"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    code: Mapped[str] = mapped_column(String(64), nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="draft")
    current_version_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("coupon_versions.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow
    )


class CouponVersion(Base):
    """A coupon's rules (currency, percent with optional cap or fixed amount, limits, people, plans, last day)."""
    __tablename__ = "coupon_versions"
    __table_args__ = (
        UniqueConstraint("coupon_id", "version", name="uq_coupon_version"),
        Index("ix_coupon_versions_coupon", "coupon_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    coupon_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("coupons.id", ondelete="CASCADE"), nullable=False
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    # Rules: app/services/coupon_service.py. Amounts are minor units in `currency`.
    discount_type: Mapped[str] = mapped_column(String(16), nullable=False, default="percent")  # percent | amount
    percent_off: Mapped[int | None] = mapped_column(Integer, nullable=True)
    amount_off: Mapped[int | None] = mapped_column(Integer, nullable=True)
    max_discount: Mapped[int | None] = mapped_column(Integer, nullable=True)  # cap for percent coupons ("10% up to ₹50")
    currency: Mapped[str | None] = mapped_column(String(8), nullable=True)  # every coupon has one: inr | usd
    applies_to_plan_ids_json: Mapped[list[int]] = mapped_column(JSON, nullable=False, default=list)  # [] = all plans
    max_redemptions: Mapped[int | None] = mapped_column(Integer, nullable=True)  # total uses; None = unlimited
    redemptions_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)  # uses held right now
    # Uses per billed account (the organization; the person for personal plans), one order each.
    max_per_customer: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default=text("1"))
    new_customers_only: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=text("false"))
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)  # last moment it works
    # Only these accounts may use it (empty = anyone).
    allowed_user_ids_json: Mapped[list[int]] = mapped_column(JSON, nullable=False, default=list, server_default=text("'[]'"))
    provider: Mapped[str] = mapped_column(String(16), nullable=False, default="manual")
    provider_coupon_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="draft")
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)


class CouponRedemption(Base):
    """One use of a coupon for one order, with a snapshot of the discount it got."""
    __tablename__ = "coupon_redemptions"
    __table_args__ = (
        Index("ix_coupon_redemptions_coupon", "coupon_version_id"),
        Index("ix_coupon_redemptions_org", "org_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    coupon_version_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("coupon_versions.id", ondelete="CASCADE"), nullable=False
    )
    org_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=True
    )
    user_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=True
    )
    subscription_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    provider_redemption_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    discount_snapshot_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    redeemed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="active")