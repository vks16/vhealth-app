"""Per-user meters for personal-plan limits (direct API use): log counts, storage estimate, monthly MCP and AI calls."""
from __future__ import annotations

from sqlalchemy.orm import Session

from app.core.limits import exceeds
from app.core.errors import VhealthError
from app.core.security import utcnow
from app.models.platform import UsageMeter, User
from app.schemas.metrics import UsageMetersOut, UsageOut


def _current_month_key() -> str:
    """The current month as YYYY-MM (UTC), used to reset monthly counters."""
    return utcnow().strftime("%Y-%m")


def get_or_create_meter(platform_db: Session, user_id: int) -> UsageMeter:
    """The user's usage meter, created at zero on first use."""
    meter = platform_db.query(UsageMeter).filter(UsageMeter.user_id == user_id).first()
    if meter is None:
        mk = _current_month_key()
        meter = UsageMeter(
            user_id=user_id,
            meal_logs_count=0,
            exercise_logs_count=0,
            storage_bytes_est=0,
            mcp_calls_month=0,
            mcp_calls_month_key=mk,
            llm_parses_month=0,
            llm_parses_month_key=mk,
        )
        platform_db.add(meter)
        platform_db.flush()
    sync_month_rollover(meter)
    return meter


def sync_month_rollover(meter: UsageMeter) -> None:
    """Reset the monthly counters when a new month has started."""
    mk = _current_month_key()
    if meter.mcp_calls_month_key != mk:
        meter.mcp_calls_month = 0
        meter.mcp_calls_month_key = mk
    if meter.llm_parses_month_key != mk:
        meter.llm_parses_month = 0
        meter.llm_parses_month_key = mk


def _user_limits(platform_db: Session, user: User) -> dict:
    """The user's own plan limits (personal plan), capped by the platform ceiling."""
    from app.services.entitlements_service import resolve_entitlements
    return resolve_entitlements(platform_db, "user", user.id).limits


def assert_platform_capacity(
    platform_db: Session,
    user: User,
    storage_mode: str,
    *,
    extra_logs: int = 1,
    extra_bytes: int = 512,
) -> None:
    """Refuse a write that would exceed the user's log or storage limits on platform storage.

    Skipped for remote_sql (their own database). Raises VhealthError(403, "plan_limit_reached").
    """
    if storage_mode != "platform":
        return
    meter = get_or_create_meter(platform_db, user.id)
    limits = _user_limits(platform_db, user)
    total_logs = meter.meal_logs_count + meter.exercise_logs_count
    if exceeds(total_logs + extra_logs, limits["logs"]) or exceeds(meter.storage_bytes_est + extra_bytes, limits["storage_bytes"]):
        raise VhealthError(
            403,
            "capacity_exceeded",
            "Storage or log limit reached for your plan. Upgrade your plan or delete old logs.",
            details={
                "logs_count": total_logs,
                "logs_limit": limits["logs"],
                "storage_bytes_est": meter.storage_bytes_est,
                "storage_bytes_limit": limits["storage_bytes"],
            },
        )


def record_platform_meal_delta(
    platform_db: Session,
    user_id: int,
    storage_mode: str,
    *,
    count_delta: int,
    bytes_delta: int,
) -> None:
    """Adjust the meal-log count and storage estimate after a meal is added or deleted (platform storage only)."""
    if storage_mode != "platform":
        return
    meter = get_or_create_meter(platform_db, user_id)
    meter.meal_logs_count = max(0, meter.meal_logs_count + count_delta)
    meter.storage_bytes_est = max(0, meter.storage_bytes_est + bytes_delta)
    platform_db.commit()


def record_platform_exercise_delta(
    platform_db: Session,
    user_id: int,
    storage_mode: str,
    *,
    count_delta: int,
    bytes_delta: int,
) -> None:
    """Adjust the exercise-log count and storage estimate after a workout is added or deleted (platform storage only)."""
    if storage_mode != "platform":
        return
    meter = get_or_create_meter(platform_db, user_id)
    meter.exercise_logs_count = max(0, meter.exercise_logs_count + count_delta)
    meter.storage_bytes_est = max(0, meter.storage_bytes_est + bytes_delta)
    platform_db.commit()


def check_and_increment_mcp_call(platform_db: Session, user: User) -> UsageMeter:
    """Count one MCP call this month, refusing (429) when the plan's monthly MCP limit is reached."""
    meter = get_or_create_meter(platform_db, user.id)
    limits = _user_limits(platform_db, user)
    if exceeds(meter.mcp_calls_month + 1, limits["mcp_calls_month"]):
        raise VhealthError(
            429,
            "mcp_quota_exceeded",
            "Monthly MCP tool call allowance reached. Upgrade your plan for more.",
            details={
                "mcp_calls_month": meter.mcp_calls_month,
                "mcp_calls_month_limit": limits["mcp_calls_month"],
            },
        )
    meter.mcp_calls_month += 1
    platform_db.commit()
    return meter


def assert_and_increment_llm_call(
    platform_db: Session,
    user: User,
    *,
    org_id: int | None = None,
    credits: int = 1,
) -> UsageMeter | None:
    """Gate and count one server-AI call against the organization's plan (app tokens) or the user's personal plan."""
    from app.services import entitlements_service, metering_service

    if org_id is not None:
        ent = entitlements_service.resolve_entitlements(platform_db, "organization", org_id)
        if not entitlements_service.is_premium(ent):
            raise VhealthError(
                403,
                "premium_required",
                "Server AI features require a plan with Server AI.",
                details={"plan_code": ent.plan_code},
            )
        limit = ent.limits.get("ai_credits_month")
        used = metering_service.get_counter(platform_db, org_id, None, None, "ai_credit", "month")
        if exceeds(used + credits, limit):
            raise VhealthError(
                429,
                "llm_quota_exceeded",
                "Monthly AI credit quota exceeded for this organization.",
                details={
                    "ai_credits_month": used,
                    "ai_credits_month_limit": limit,
                },
            )
        metering_service.increment_counter(platform_db, org_id, None, None, "ai_credit", credits, "month")
        return None

    ent = entitlements_service.resolve_entitlements(platform_db, "user", user.id)
    if not entitlements_service.is_premium(ent):
        raise VhealthError(
            403,
            "premium_required",
            "Server AI features require the Premium plan.",
            details={"plan_tier": user.plan_tier},
        )
    meter = get_or_create_meter(platform_db, user.id)
    limit = ent.limits.get("ai_credits_month")
    if exceeds(meter.llm_parses_month + 1, limit):
        raise VhealthError(
            429,
            "llm_quota_exceeded",
            "Monthly Premium AI parse quota exceeded.",
            details={
                "llm_parses_month": meter.llm_parses_month,
                "llm_parses_month_limit": limit,
            },
        )
    meter.llm_parses_month += 1
    platform_db.commit()
    return meter


def build_usage_out(platform_db: Session, user: User, storage_mode: str) -> UsageOut:
    """The user's plan, storage mode and usage against each limit, for GET /usage."""
    meter = get_or_create_meter(platform_db, user.id)
    limits = _user_limits(platform_db, user)
    platform_db.commit()
    return UsageOut(
        plan_tier=user.plan_tier,
        storage_mode=storage_mode,
        meters=UsageMetersOut(
            logs_count=meter.meal_logs_count + meter.exercise_logs_count,
            logs_limit=limits["logs"],
            storage_bytes_est=meter.storage_bytes_est,
            storage_bytes_limit=limits["storage_bytes"],
            rest_requests_day_limit=limits["rest_requests_day"],
            mcp_calls_month=meter.mcp_calls_month,
            mcp_calls_month_limit=limits["mcp_calls_month"],
            mcp_calls_month_key=meter.mcp_calls_month_key,
            llm_parses_month=meter.llm_parses_month,
            llm_parses_month_limit=limits["ai_credits_month"],
            llm_parses_month_key=meter.llm_parses_month_key,
        ),
    )
