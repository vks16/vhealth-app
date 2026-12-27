"""The /dashboard analytics: intake, exercise and weight over a date range, bucketed by day, week or month."""
from __future__ import annotations

import calendar
import re
from collections import defaultdict
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy.orm import Session, selectinload

from app.core.errors import VhealthError
from app.core.security import ensure_utc, utcnow
from app.models.domain import BodyMetricLog, ExerciseLog, MealLog
from app.models.platform import User
from app.schemas.metrics import (
    DashboardAveragesOut,
    DashboardBodyMetricsOut,
    DashboardBreakdownsOut,
    DashboardBucketIntakeOut,
    DashboardBucketOutflowOut,
    DashboardOut,
    DashboardPeriodOut,
    DashboardSeriesPointOut,
    DashboardSummaryOut,
    DashboardTotalsOut,
)
from app.services.exercises_service import effective_calories_burned
from app.services.meals_service import effective_item_macro, get_or_create_profile
from app.services.metrics_service import body_metric_to_out

VALID_INCLUDES = {"summary", "series", "breakdowns", "body_metrics"}


def _resolve_date_range(
    tz: ZoneInfo,
    *,
    start_date: str | None,
    end_date: str | None,
    month: str | None,
    year: str | None,
    granularity: str | None,
) -> tuple[date, date, str]:
    """Turn the query parameters into (start, end, granularity) in the user's timezone.

    Accepts start/end dates, a month (YYYY-MM) or a year (YYYY), not combined; defaults to the last 7 days.
    Raises VhealthError(422, "invalid_range") for bad or conflicting values.
    """
    today = utcnow().astimezone(tz).date()

    if year is not None:
        if any(x is not None for x in (month, start_date, end_date)):
            raise VhealthError(422, "invalid_range", "year cannot be combined with month, start_date, or end_date")
        if not re.fullmatch(r"\d{4}", year):
            raise VhealthError(422, "invalid_range", "year must be YYYY")
        y = int(year)
        s, e = date(y, 1, 1), date(y, 12, 31)
    elif month is not None:
        if start_date is not None or end_date is not None:
            raise VhealthError(422, "invalid_range", "month cannot be combined with start_date or end_date")
        if not re.fullmatch(r"\d{4}-\d{2}", month):
            raise VhealthError(422, "invalid_range", "month must be YYYY-MM")
        y_str, m_str = month.split("-")
        y, m = int(y_str), int(m_str)
        if not 1 <= m <= 12:
            raise VhealthError(422, "invalid_range", "month out of range")
        s = date(y, m, 1)
        last_dom = date(y, m, calendar.monthrange(y, m)[1])
        e = min(last_dom, today) if (y == today.year and m == today.month) else last_dom
    elif start_date is not None or end_date is not None:
        if not (start_date and end_date):
            raise VhealthError(422, "invalid_range", "Both start_date and end_date are required")
        try:
            s = date.fromisoformat(start_date)
            e = date.fromisoformat(end_date)
        except ValueError as exc:
            raise VhealthError(422, "invalid_range", "start_date and end_date must be YYYY-MM-DD") from exc
        if s > e:
            raise VhealthError(422, "invalid_range", "start_date must be <= end_date")
        if (e - s).days + 1 > 366:
            raise VhealthError(422, "invalid_range", "Date range span cannot exceed 366 days")
    else:
        s = today.replace(day=1)
        e = today

    span_days = (e - s).days + 1
    if granularity is None:
        resolved_granularity = "month" if (year is not None or span_days > 90) else "day"
    else:
        if granularity not in {"day", "week", "month"}:
            raise VhealthError(422, "invalid_granularity", "granularity must be day, week, or month")
        resolved_granularity = granularity

    return s, e, resolved_granularity


def _iter_buckets(start: date, end: date, granularity: str) -> list[tuple[date, date, str]]:
    """The chart buckets between start and end: (bucket start, bucket end, label) per day, ISO week or month."""
    buckets: list[tuple[date, date, str]] = []
    if granularity == "day":
        cur = start
        while cur <= end:
            buckets.append((cur, cur, cur.isoformat()))
            cur += timedelta(days=1)
    elif granularity == "week":
        cur = start
        while cur <= end:
            week_end = min(end, cur + timedelta(days=6 - cur.weekday()))
            iso = cur.isocalendar()
            buckets.append((cur, week_end, f"{iso.year}-W{iso.week:02d}"))
            cur = week_end + timedelta(days=1)
    else:  # month
        cur = start
        while cur <= end:
            last_dom = date(cur.year, cur.month, calendar.monthrange(cur.year, cur.month)[1])
            bucket_end = min(end, last_dom)
            buckets.append((cur, bucket_end, f"{cur.year:04d}-{cur.month:02d}"))
            cur = bucket_end + timedelta(days=1)
    return buckets


def _bucket_key(local_d: date, start: date, granularity: str) -> str:
    """The label of the bucket a local date falls in, matching ``_iter_buckets``."""
    if granularity == "day":
        return local_d.isoformat()
    if granularity == "week":
        iso = local_d.isocalendar()
        return f"{iso.year}-W{iso.week:02d}"
    return f"{local_d.year:04d}-{local_d.month:02d}"


def build_dashboard(
    domain_db: Session,
    user: User,
    *,
    start_date: str | None = None,
    end_date: str | None = None,
    month: str | None = None,
    year: str | None = None,
    granularity: str | None = None,
    include: str | None = None,
) -> DashboardOut:
    """Build the dashboard response for a date range; ``include`` limits which sections are computed."""
    tz = ZoneInfo(user.timezone)
    s, e, gran = _resolve_date_range(
        tz,
        start_date=start_date,
        end_date=end_date,
        month=month,
        year=year,
        granularity=granularity,
    )

    if include:
        parts = {p.strip() for p in include.split(",") if p.strip()}
        unknown = parts - VALID_INCLUDES
        if unknown:
            raise VhealthError(422, "invalid_include", f"Unsupported include fields: {sorted(unknown)}")
    else:
        parts = set(VALID_INCLUDES)

    start_utc = datetime.combine(s, time.min, tzinfo=tz).astimezone(timezone.utc)
    end_utc = datetime.combine(e + timedelta(days=1), time.min, tzinfo=tz).astimezone(timezone.utc)

    meals = (
        domain_db.query(MealLog)
        .options(selectinload(MealLog.items))
        .filter(
            MealLog.user_id == user.id,
            MealLog.eaten_at >= start_utc,
            MealLog.eaten_at < end_utc,
            MealLog.parse_status != "failed",
        )
        .all()
    )
    exercises = (
        domain_db.query(ExerciseLog)
        .filter(
            ExerciseLog.user_id == user.id,
            ExerciseLog.performed_at >= start_utc,
            ExerciseLog.performed_at < end_utc,
            ExerciseLog.parse_status != "failed",
        )
        .all()
    )

    intake_days: set[date] = set()
    outflow_days: set[date] = set()
    total_cals = total_prot = total_carbs = total_fat = total_fiber = 0.0
    total_burned = total_ex_mins = 0.0

    bucket_intake: dict[str, dict[str, float | int]] = defaultdict(
        lambda: {"cals": 0.0, "prot": 0.0, "carbs": 0.0, "fat": 0.0, "fiber": 0.0, "count": 0}
    )
    bucket_outflow: dict[str, dict[str, float | int]] = defaultdict(
        lambda: {"burned": 0.0, "mins": 0.0, "count": 0}
    )
    by_category: dict[str, dict[str, float | int]] = defaultdict(lambda: {"calories_kcal": 0.0, "meal_count": 0})
    by_activity: dict[str, dict[str, float | int]] = defaultdict(
        lambda: {"calories_burned_kcal": 0.0, "duration_minutes": 0.0, "exercise_count": 0}
    )

    for m in meals:
        local_d = ensure_utc(m.eaten_at).astimezone(tz).date()
        intake_days.add(local_d)
        bkey = _bucket_key(local_d, s, gran)
        cat = m.meal_category or "uncategorized"
        meal_cals = meal_prot = meal_carbs = meal_fat = meal_fiber = 0.0
        for item in m.items:
            meal_cals += effective_item_macro(item, "calories_kcal")
            meal_prot += effective_item_macro(item, "protein_g")
            meal_carbs += effective_item_macro(item, "carbs_g")
            meal_fat += effective_item_macro(item, "fat_g")
            meal_fiber += effective_item_macro(item, "fiber_g")
        total_cals += meal_cals
        total_prot += meal_prot
        total_carbs += meal_carbs
        total_fat += meal_fat
        total_fiber += meal_fiber

        bi = bucket_intake[bkey]
        bi["cals"] = float(bi["cals"]) + meal_cals
        bi["prot"] = float(bi["prot"]) + meal_prot
        bi["carbs"] = float(bi["carbs"]) + meal_carbs
        bi["fat"] = float(bi["fat"]) + meal_fat
        bi["fiber"] = float(bi["fiber"]) + meal_fiber
        bi["count"] = int(bi["count"]) + 1

        by_category[cat]["calories_kcal"] = round(float(by_category[cat]["calories_kcal"]) + meal_cals, 2)
        by_category[cat]["meal_count"] = int(by_category[cat]["meal_count"]) + 1

    for ex in exercises:
        local_d = ensure_utc(ex.performed_at).astimezone(tz).date()
        outflow_days.add(local_d)
        bkey = _bucket_key(local_d, s, gran)
        burned = effective_calories_burned(ex)
        mins = float(ex.duration_minutes or 0.0)
        total_burned += burned
        total_ex_mins += mins

        bo = bucket_outflow[bkey]
        bo["burned"] = float(bo["burned"]) + burned
        bo["mins"] = float(bo["mins"]) + mins
        bo["count"] = int(bo["count"]) + 1

        atype = ex.activity_type or "other"
        by_activity[atype]["calories_burned_kcal"] = round(
            float(by_activity[atype]["calories_burned_kcal"]) + burned, 2
        )
        by_activity[atype]["duration_minutes"] = round(
            float(by_activity[atype]["duration_minutes"]) + mins, 2
        )
        by_activity[atype]["exercise_count"] = int(by_activity[atype]["exercise_count"]) + 1

    days_in_range = (e - s).days + 1
    net_cals = total_cals - total_burned

    summary_out = None
    if "summary" in parts:
        profile = get_or_create_profile(domain_db, user.id)
        summary_out = DashboardSummaryOut(
            days_in_range=days_in_range,
            days_with_intake=len(intake_days),
            days_with_outflow=len(outflow_days),
            totals=DashboardTotalsOut(
                intake_calories_kcal=round(total_cals, 2),
                outflow_calories_kcal=round(total_burned, 2),
                net_calories_kcal=round(net_cals, 2),
                protein_g=round(total_prot, 2),
                carbs_g=round(total_carbs, 2),
                fat_g=round(total_fat, 2),
                fiber_g=round(total_fiber, 2),
                exercise_minutes=round(total_ex_mins, 2),
            ),
            daily_averages=DashboardAveragesOut(
                intake_calories_kcal=round(total_cals / days_in_range, 2),
                outflow_calories_kcal=round(total_burned / days_in_range, 2),
                net_calories_kcal=round(net_cals / days_in_range, 2),
                protein_g=round(total_prot / days_in_range, 2),
                carbs_g=round(total_carbs / days_in_range, 2),
                fat_g=round(total_fat / days_in_range, 2),
                fiber_g=round(total_fiber / days_in_range, 2),
                exercise_minutes=round(total_ex_mins / days_in_range, 2),
            ),
            targets={
                "calories_kcal": profile.daily_calorie_target_kcal,
                "protein_g": profile.daily_protein_target_g,
                "carbs_g": profile.daily_carbs_target_g,
                "fat_g": profile.daily_fat_target_g,
                "fiber_g": profile.daily_fiber_target_g,
            },
        )

    series_out = None
    if "series" in parts:
        series_out = []
        for bs, be, label in _iter_buckets(s, e, gran):
            bi = bucket_intake[label]
            bo = bucket_outflow[label]
            cals_b = float(bi["cals"])
            burned_b = float(bo["burned"])
            series_out.append(
                DashboardSeriesPointOut(
                    bucket_start=bs.isoformat(),
                    bucket_end=be.isoformat(),
                    label=label,
                    intake=DashboardBucketIntakeOut(
                        calories_kcal=round(cals_b, 2),
                        protein_g=round(float(bi["prot"]), 2),
                        carbs_g=round(float(bi["carbs"]), 2),
                        fat_g=round(float(bi["fat"]), 2),
                        fiber_g=round(float(bi["fiber"]), 2),
                        meal_count=int(bi["count"]),
                    ),
                    outflow=DashboardBucketOutflowOut(
                        calories_burned_kcal=round(burned_b, 2),
                        duration_minutes=round(float(bo["mins"]), 2),
                        exercise_count=int(bo["count"]),
                    ),
                    net_calories_kcal=round(cals_b - burned_b, 2),
                )
            )

    breakdowns_out = None
    if "breakdowns" in parts:
        breakdowns_out = DashboardBreakdownsOut(
            intake_by_meal_category=dict(by_category),
            outflow_by_activity_type=dict(by_activity),
        )

    body_metrics_out = None
    if "body_metrics" in parts:
        bm_rows = (
            domain_db.query(BodyMetricLog)
            .filter(
                BodyMetricLog.user_id == user.id,
                BodyMetricLog.recorded_at >= start_utc,
                BodyMetricLog.recorded_at < end_utc,
            )
            .order_by(BodyMetricLog.recorded_at.asc(), BodyMetricLog.id.asc())
            .all()
        )
        points = [body_metric_to_out(r) for r in bm_rows]
        latest_row = (
            domain_db.query(BodyMetricLog)
            .filter(BodyMetricLog.user_id == user.id, BodyMetricLog.recorded_at < end_utc)
            .order_by(BodyMetricLog.recorded_at.desc(), BodyMetricLog.id.desc())
            .first()
        )
        latest_w = latest_row.weight_kg if latest_row else None
        delta_w = round(points[-1].weight_kg - points[0].weight_kg, 2) if len(points) >= 2 else None
        body_metrics_out = DashboardBodyMetricsOut(
            latest_weight_kg=latest_w,
            weight_delta_kg=delta_w,
            points=points,
        )

    return DashboardOut(
        period=DashboardPeriodOut(
            start_date=s.isoformat(),
            end_date=e.isoformat(),
            timezone=user.timezone,
            granularity=gran,
        ),
        summary=summary_out,
        series=series_out,
        breakdowns=breakdowns_out,
        body_metrics=body_metrics_out,
    )
