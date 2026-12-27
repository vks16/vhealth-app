"""Subscription lifecycle helpers: ending trials, grace periods, and month-end overage invoices.

Payments themselves live in ``app/payments`` (methods) and ``order_service`` (orders).
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from sqlalchemy.orm import Session

from app.models.billing import Subscription
from app.models.usage import UsagePeriod
from app.services import settings_service


def expire_trials(platform_db: Session) -> int:
    """Expire trials that have ended. Downgrade to Free. Returns count."""
    now = datetime.now(timezone.utc)
    expired = platform_db.query(Subscription).filter(
        Subscription.status == "trialing",
        Subscription.trial_ends_at.isnot(None),
        Subscription.trial_ends_at <= now,
    ).all()
    count = 0
    for sub in expired:
        sub.status = "canceled"
        sub.ended_at = now
        platform_db.commit()
        count += 1
    return count


def process_grace_periods(platform_db: Session) -> int:
    """Process subscriptions past grace period. Returns count."""
    grace_days = 7
    try:
        grace_days = settings_service.get_int(platform_db, "billing.grace_days", 7)
    except Exception:
        pass
    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(days=grace_days)
    past_due = platform_db.query(Subscription).filter(
        Subscription.status == "past_due",
        Subscription.current_period_end.isnot(None),
        Subscription.current_period_end <= cutoff,
    ).all()
    count = 0
    for sub in past_due:
        sub.status = "unpaid"
        platform_db.commit()
        count += 1
    return count


def close_period_and_invoice_overage(platform_db: Session, org_id: int) -> None:
    """Close billing period and create overage invoice if needed."""
    from app.services.metering_service import get_counter
    now = datetime.now(timezone.utc)
    period_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    period_end = (period_start.replace(month=period_start.month % 12 + 1, day=1) if period_start.month < 12 else period_start.replace(year=period_start.year + 1, month=1, day=1)) - timedelta(days=1)

    meters = ["api_request", "mcp_call", "ai_credit", "storage_byte"]
    for meter in meters:
        used = get_counter(platform_db, org_id, None, None, meter, "month")
        # Get included from entitlements
        from app.services.entitlements_service import resolve_entitlements
        ent = resolve_entitlements(platform_db, "organization", org_id)
        limits = ent.limits or {}
        key_map = {"api_request": "api_requests_month", "mcp_call": "mcp_calls_month", "ai_credit": "ai_credits_month", "storage_byte": "storage_bytes"}
        included = limits.get(key_map.get(meter, ""), 0)
        if included is None:  # unlimited on this plan: everything used is included
            included = used
        overage = max(0, used - included)
        if overage > 0:
            # Create usage period record
            period = UsagePeriod(
                org_id=org_id,
                meter=meter,
                period_start=period_start.strftime("%Y-%m-%d"),
                period_end=period_end.strftime("%Y-%m-%d"),
                included_quantity=included,
                used_quantity=used,
                overage_quantity=overage,
                overage_amount=0,
                currency="usd",
                status="closed",
            )
            platform_db.add(period)
            platform_db.commit()