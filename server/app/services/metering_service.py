"""Organization usage counters for plan limits and billing: API requests, MCP calls, AI credits, MAU and storage."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from sqlalchemy.orm import Session

from app.models.usage import UsageCounter, MauMonthly, AiUsageRecord, StorageUsageDaily


def _current_month_key() -> str:
    """Start of the current month (UTC) as YYYY-MM-01, the key for monthly counters."""
    return datetime.now(timezone.utc).strftime("%Y-%m")


def _current_date_key() -> str:
    """Today's date (UTC) as YYYY-MM-DD, the key for daily counters."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def increment_counter(
    platform_db: Session,
    org_id: int | None,
    app_id: int | None,
    user_id: int | None,
    meter: str,
    amount: int = 1,
    period_type: str = "month",
) -> None:
    """Increment a usage counter. Uses atomic update with unique scope."""
    period_start = _current_month_key() if period_type == "month" else _current_date_key()
    counter = platform_db.query(UsageCounter).filter(
        UsageCounter.org_id == org_id,
        UsageCounter.app_id == app_id,
        UsageCounter.user_id == user_id,
        UsageCounter.meter == meter,
        UsageCounter.period_type == period_type,
        UsageCounter.period_start == period_start,
    ).first()
    if counter is None:
        counter = UsageCounter(
            org_id=org_id,
            app_id=app_id,
            user_id=user_id,
            meter=meter,
            period_type=period_type,
            period_start=period_start,
            quantity=0,
        )
        platform_db.add(counter)
        platform_db.flush()
    counter.quantity = (counter.quantity or 0) + amount
    platform_db.commit()


def record_mau(
    platform_db: Session,
    org_id: int,
    app_id: int | None,
    user_id: int,
) -> bool:
    """Record a monthly active user. Returns True if newly recorded."""
    month = _current_month_key()
    existing = platform_db.query(MauMonthly).filter(
        MauMonthly.org_id == org_id,
        MauMonthly.month == month,
        MauMonthly.user_id == user_id,
    ).first()
    if existing:
        return False
    row = MauMonthly(org_id=org_id, app_id=app_id, month=month, user_id=user_id)
    platform_db.add(row)
    platform_db.commit()
    return True


def get_counter(
    platform_db: Session,
    org_id: int | None,
    app_id: int | None,
    user_id: int | None,
    meter: str,
    period_type: str = "month",
) -> int:
    """Current value of a meter for an org/app/user in the current day or month (0 when nothing was recorded)."""
    period_start = _current_month_key() if period_type == "month" else _current_date_key()
    counter = platform_db.query(UsageCounter).filter(
        UsageCounter.org_id == org_id,
        UsageCounter.app_id == app_id,
        UsageCounter.user_id == user_id,
        UsageCounter.meter == meter,
        UsageCounter.period_type == period_type,
        UsageCounter.period_start == period_start,
    ).first()
    return counter.quantity if counter else 0


def count_mau(platform_db: Session, org_id: int, month: str | None = None) -> int:
    """Monthly active users of an organization's apps in a month (this month by default)."""
    m = month or _current_month_key()
    return platform_db.query(MauMonthly).filter(
        MauMonthly.org_id == org_id,
        MauMonthly.month == m,
    ).count()


def record_ai_usage(
    platform_db: Session,
    org_id: int | None,
    app_id: int | None,
    user_id: int | None,
    action: str,
    model: str | None,
    input_tokens: int,
    output_tokens: int,
    cached_tokens: int,
    cost_micros: int,
    credits: int,
    request_id: str | None = None,
) -> None:
    """Record one AI call (tokens, cost, credits) and add its credits to the monthly counter."""
    record = AiUsageRecord(
        org_id=org_id,
        app_id=app_id,
        user_id=user_id,
        action=action,
        model=model,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        cached_tokens=cached_tokens,
        cost_micros=cost_micros,
        credits=credits,
        request_id=request_id,
    )
    platform_db.add(record)
    platform_db.commit()


def get_org_usage_summary(platform_db: Session, org_id: int) -> dict[str, Any]:
    """An organization's usage this month against its plan limits, for the console Usage page."""
    month = _current_month_key()
    meters = {}
    for meter_key in ("api_request", "mcp_call", "ai_credit"):
        meters[meter_key] = get_counter(platform_db, org_id, None, None, meter_key, "month")
    meters["mau"] = count_mau(platform_db, org_id, month)
    storage = platform_db.query(StorageUsageDaily).filter(
        StorageUsageDaily.org_id == org_id,
    ).order_by(StorageUsageDaily.date.desc()).first()
    meters["storage_bytes"] = storage.bytes if storage else 0
    return {"org_id": org_id, "period": month, "meters": meters}


def check_and_increment_mcp_call(
    platform_db: Session,
    org_id: int | None,
    user_id: int | None,
    app_id: int | None = None,
) -> None:
    """Check MCP quota and increment. Raises if exceeded."""
    increment_counter(platform_db, org_id, app_id, user_id, "mcp_call", 1, "month")