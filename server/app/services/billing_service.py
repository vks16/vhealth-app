"""Billing records: billing accounts, subscriptions, payments and provider webhook events."""
from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy.orm import Session

from app.core.errors import VhealthError
from app.models.billing import (
    BillingAccount, Subscription, Payment, BillingEvent,
)
from app.models.pricing import PlanVersion, PlanPrice
from app.services.pricing_service import PERIOD_DAYS


def create_billing_account(
    platform_db: Session,
    owner_type: str,
    owner_id: int,
    provider: str,
    billing_email: str | None = None,
    country: str | None = None,
) -> BillingAccount:
    """Create the billing account for an owner (organization or user). Commits."""
    ba = BillingAccount(
        owner_type=owner_type,
        owner_id=owner_id,
        provider=provider,
        billing_email=billing_email,
        country=country,
        currency="inr" if country == "IN" else "usd",
        status="active",
    )
    platform_db.add(ba)
    platform_db.commit()
    platform_db.refresh(ba)
    return ba


def create_subscription(
    platform_db: Session,
    owner_type: str,
    owner_id: int,
    plan_version_id: int,
    plan_price_id: int,
    billing_account_id: int,
    provider: str,
    trial_days: int = 0,
    coupon_redemption_id: int | None = None,
) -> Subscription:
    """Start a subscription on a plan version and price. Commits.

    With ``trial_days`` it starts ``trialing`` until the trial ends; otherwise ``active`` for one period
    (``PERIOD_DAYS``: 30, 91 or 365 days).
    """
    pv = platform_db.query(PlanVersion).filter(PlanVersion.id == plan_version_id).first()
    pp = platform_db.query(PlanPrice).filter(PlanPrice.id == plan_price_id).first()
    if pv is None or pp is None:
        raise VhealthError(404, "not_found", "Plan version or price not found")

    now = datetime.now(timezone.utc)
    trial_ends = None
    status = "active"
    if trial_days > 0:
        status = "trialing"
        trial_ends = now + __import__("datetime").timedelta(days=trial_days)

    sub = Subscription(
        owner_type=owner_type,
        owner_id=owner_id,
        plan_version_id=plan_version_id,
        plan_price_id=plan_price_id,
        billing_account_id=billing_account_id,
        provider=provider,
        status=status,
        currency=pp.currency,
        interval=pp.interval,
        unit_amount=pp.unit_amount,
        trial_days_snapshot=trial_days,
        trial_started_at=now if trial_days > 0 else None,
        trial_ends_at=trial_ends,
        current_period_start=now,
        current_period_end=now + __import__("datetime").timedelta(days=PERIOD_DAYS.get(pp.interval, 30)),
        coupon_redemption_id=coupon_redemption_id,
    )
    platform_db.add(sub)
    platform_db.commit()
    platform_db.refresh(sub)
    return sub


def handle_webhook_event(
    platform_db: Session,
    provider: str,
    event_id: str,
    event_type: str,
    payload: dict,
    processor=None,
) -> None:
    """Store a webhook event and run `processor` on it once. Idempotent per (provider, event_id).

    A failing processor leaves the event `failed` with the error, and the provider
    retry (same event id) runs it again.
    """
    existing = platform_db.query(BillingEvent).filter(
        BillingEvent.provider == provider,
        BillingEvent.event_id == event_id,
    ).first()
    if existing is not None and existing.status == "processed":
        return
    event = existing or BillingEvent(
        provider=provider, event_id=event_id, event_type=event_type, payload_json=payload, status="pending",
    )
    if existing is None:
        platform_db.add(event)
        platform_db.commit()
    try:
        if processor is not None:
            processor(platform_db, payload)
        event.status, event.error = "processed", None
    except Exception as exc:  # recorded for the platform admin; the provider retries
        platform_db.rollback()
        event = platform_db.query(BillingEvent).filter(BillingEvent.id == event.id).first()
        event.status, event.error = "failed", str(exc)[:2000]
    event.processed_at = datetime.now(timezone.utc)
    platform_db.commit()


def record_payment(
    platform_db: Session,
    invoice_id: int | None,
    provider: str,
    provider_payment_id: str | None,
    amount: int,
    currency: str,
    status: str = "succeeded",
) -> Payment:
    """Record a payment against an invoice."""
    payment = Payment(
        invoice_id=invoice_id,
        provider=provider,
        provider_payment_id=provider_payment_id,
        amount=amount,
        currency=currency,
        status=status,
        paid_at=datetime.now(timezone.utc) if status == "succeeded" else None,
    )
    platform_db.add(payment)
    platform_db.commit()
    platform_db.refresh(payment)
    return payment


def get_subscription(platform_db: Session, owner_type: str, owner_id: int) -> Subscription | None:
    """The owner's most recent subscription (any status), or None."""
    return platform_db.query(Subscription).filter(
        Subscription.owner_type == owner_type,
        Subscription.owner_id == owner_id,
    ).order_by(Subscription.created_at.desc()).first()