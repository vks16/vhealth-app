"""Plans and pricing: plan versions and prices, the plan editor's rules, GST split and pricing publications."""
from __future__ import annotations

import hashlib
import json
import logging
from datetime import datetime, timezone
from typing import Any

import httpx
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.errors import VhealthError
from app.models.pricing import Plan, PlanVersion, PlanPrice, PricingPublication

logger = logging.getLogger(__name__)


def create_plan(platform_db: Session, code: str, name: str, audience: str = "developer") -> Plan:
    """Create a draft plan with a unique code. Raises VhealthError(409) if the code exists."""
    existing = platform_db.query(Plan).filter(Plan.code == code).first()
    if existing:
        raise VhealthError(409, "plan_exists", f"Plan with code '{code}' already exists")
    plan = Plan(code=code, name=name, audience=audience, status="draft")
    platform_db.add(plan)
    platform_db.commit()
    platform_db.refresh(plan)
    return plan


def create_plan_version(
    platform_db: Session,
    plan_id: int,
    limits: dict[str, Any],
    features: dict[str, Any],
    trial_days: int = 0,
) -> PlanVersion:
    """Add a draft version with limits, features and trial days to a plan."""
    plan = platform_db.query(Plan).filter(Plan.id == plan_id).first()
    if plan is None:
        raise VhealthError(404, "not_found", "Plan not found")
    last = platform_db.query(PlanVersion).filter(PlanVersion.plan_id == plan_id).order_by(PlanVersion.version.desc()).first()
    next_version = (last.version + 1) if last else 1
    pv = PlanVersion(
        plan_id=plan_id,
        version=next_version,
        status="draft",
        limits_json=limits,
        features_json=features,
        trial_days=trial_days,
    )
    platform_db.add(pv)
    platform_db.commit()
    platform_db.refresh(pv)
    return pv


def add_plan_price(
    platform_db: Session,
    plan_version_id: int,
    provider: str,
    currency: str,
    interval: str,
    unit_amount: int,
    provider_price_id: str | None = None,
) -> PlanPrice:
    """Add a price (minor units) for a currency and interval to a version."""
    pv = platform_db.query(PlanVersion).filter(PlanVersion.id == plan_version_id).first()
    if pv is None:
        raise VhealthError(404, "not_found", "Plan version not found")
    price = PlanPrice(
        plan_version_id=plan_version_id,
        provider=provider,
        currency=currency,
        interval=interval,
        unit_amount=unit_amount,
        provider_price_id=provider_price_id,
        active=True,
    )
    platform_db.add(price)
    platform_db.commit()
    platform_db.refresh(price)
    return price


def publish_plan_version(platform_db: Session, plan_version_id: int, published_by: int | None = None) -> PlanVersion:
    """Make a version the plan's current one (after checking its price grid); a draft plan becomes active."""
    pv = platform_db.query(PlanVersion).filter(PlanVersion.id == plan_version_id).first()
    if pv is None:
        raise VhealthError(404, "not_found", "Plan version not found")
    if pv.status == "published":
        raise VhealthError(400, "already_published", "Plan version already published")
    validate_price_grid(price_grid(platform_db, pv.id))  # needs at least one priced interval, INR and USD
    pv.status = "published"
    pv.published_at = datetime.now(timezone.utc)
    pv.published_by = published_by
    # Update plan's current_version_id
    plan = platform_db.query(Plan).filter(Plan.id == pv.plan_id).first()
    if plan:
        plan.current_version_id = pv.id
        if plan.status == "draft":  # first publish starts selling; an inactive plan stays inactive
            plan.status = "active"
    platform_db.commit()
    platform_db.refresh(pv)
    return pv


def create_pricing_publication(platform_db: Session, published_by: int | None = None, notes: str | None = None) -> PricingPublication:
    """Create an immutable pricing publication snapshot from all published plans."""
    plans = platform_db.query(Plan).filter(Plan.status == "active", Plan.visibility == "public").all()
    snapshot_plans = []
    for plan in plans:
        pv = platform_db.query(PlanVersion).filter(
            PlanVersion.id == plan.current_version_id
        ).first() if plan.current_version_id else None
        if pv is None or pv.status != "published":
            continue
        prices = platform_db.query(PlanPrice).filter(
            PlanPrice.plan_version_id == pv.id, PlanPrice.active == True
        ).all()
        price_map = {}
        for p in prices:
            price_map.setdefault(p.currency, {})[p.interval] = p.unit_amount
        snapshot_plans.append({
            "code": plan.code,
            "name": plan.name,
            "audience": plan.audience,
            "version": pv.version,
            "limits": pv.limits_json or {},
            "features": pv.features_json or {},
            "trial_days": pv.trial_days,
            "prices": price_map,
        })

    snapshot = {
        "schema_version": 1,
        "published_at": datetime.now(timezone.utc).isoformat(),
        "plans": snapshot_plans,
    }
    content = json.dumps(snapshot, sort_keys=True)
    content_hash = hashlib.sha256(content.encode()).hexdigest()

    # Version number
    last_pub = platform_db.query(PricingPublication).order_by(PricingPublication.version.desc()).first()
    next_version = (last_pub.version + 1) if last_pub else 1

    # Mark previous as superseded
    platform_db.query(PricingPublication).filter(
        PricingPublication.status == "published"
    ).update({"status": "superseded"})

    pub = PricingPublication(
        version=next_version,
        snapshot_json=snapshot,
        hash=content_hash,
        status="published",
        published_by=published_by,
        notes=notes,
    )
    platform_db.add(pub)
    platform_db.commit()
    platform_db.refresh(pub)
    return pub


def dispatch_pricing_published(pub: PricingPublication) -> None:
    """Trigger the `pricing-published` repository_dispatch that rebuilds the public website, which lives in its own repository.

    Best effort: the publication is already committed, so a GitHub failure is logged, never raised.
    """
    settings = get_settings()
    if not (settings.github_dispatch_token and settings.github_repo):
        return
    try:
        resp = httpx.post(
            f"https://api.github.com/repos/{settings.github_repo}/dispatches",
            headers={
                "Accept": "application/vnd.github+json",
                "Authorization": f"Bearer {settings.github_dispatch_token}",
                "X-GitHub-Api-Version": "2022-11-28",
            },
            json={
                "event_type": "pricing-published",
                "client_payload": {"publication_id": pub.id, "version": pub.version, "hash": pub.hash},
            },
            timeout=5.0,
        )
        resp.raise_for_status()
    except httpx.HTTPError as exc:
        logger.warning("pricing-published dispatch for publication %s failed: %s", pub.id, exc)


# --- Plan editor ---

INTERVALS = ("month", "quarter", "year")
CURRENCIES = ("inr", "usd")
PERIOD_DAYS = {"month": 30, "quarter": 91, "year": 365}
def gst_rate_percent() -> int:
    """GST charged on INR prices, from ``GST_RATE_PERCENT`` in ``.env`` (default 18).

    Only Indian customers (billing country IN, priced in INR) pay GST; USD prices are exports at 0%.
    """
    return get_settings().gst_rate_percent


def gst_split(inclusive: int, rate: int | None = None) -> tuple[int, int]:
    """Split a GST-inclusive amount (minor units) into (base, gst) that add up exactly.

    Base rounds half up, matching the admin editor's preview (Math.round in the browser).

    Args:
        inclusive: the price the customer pays, GST included.
        rate: GST percent; defaults to :func:`gst_rate_percent`.
    """
    rate = gst_rate_percent() if rate is None else rate
    base = (inclusive * 100 * 2 + (100 + rate)) // (2 * (100 + rate))
    return base, inclusive - base


def choose_price(platform_db: Session, pv: PlanVersion, interval: str, currency: str) -> PlanPrice:
    """The version's price for an interval in the owner's currency (any currency if that one's missing).

    Raises:
        VhealthError(404, "not_found"): the version doesn't sell this interval.
    """
    prices = platform_db.query(PlanPrice).filter(
        PlanPrice.plan_version_id == pv.id, PlanPrice.interval == interval, PlanPrice.active.is_(True)
    ).all()
    if not prices:
        raise VhealthError(404, "not_found", "Price not found for this interval")
    return sorted(prices, key=lambda p: (0 if p.currency == currency else 1, 0 if p.provider == "manual" else 1))[0]


def version_subscriber_count(platform_db: Session, plan_version_id: int) -> int:
    """Subscriptions ever started on this version (any status): a used version is locked."""
    from app.models.billing import Subscription
    return platform_db.query(Subscription).filter(Subscription.plan_version_id == plan_version_id).count()


def price_grid(platform_db: Session, plan_version_id: int) -> dict[str, dict[str, int]]:
    """A version's prices as {currency: {interval: amount}}."""
    rows = platform_db.query(PlanPrice).filter(
        PlanPrice.plan_version_id == plan_version_id, PlanPrice.active.is_(True)
    ).all()
    grid: dict[str, dict[str, int]] = {}
    for p in rows:
        grid.setdefault(p.currency, {})[p.interval] = p.unit_amount
    return grid


def validate_price_grid(prices: dict[str, dict[str, int | None]]) -> dict[str, dict[str, int]]:
    """{currency: {interval: amount}} -> cleaned grid. Blank (None/missing) = not sold, 0 = free.

    Every offered interval needs both INR and USD, and at least one interval must be offered.
    """
    unknown_cur = set(prices) - set(CURRENCIES)
    if unknown_cur:
        raise VhealthError(422, "invalid_prices", f"Unknown currency: {', '.join(sorted(unknown_cur))}")
    clean: dict[str, dict[str, int]] = {c: {} for c in CURRENCIES}
    for cur, by_interval in prices.items():
        for interval, amount in (by_interval or {}).items():
            if interval not in INTERVALS:
                raise VhealthError(422, "invalid_prices", f"Unknown interval: {interval}")
            if amount is None:
                continue
            if not isinstance(amount, int) or isinstance(amount, bool) or amount < 0:
                raise VhealthError(422, "invalid_prices", f"{cur.upper()} {interval} price must be a whole amount of 0 or more")
            clean[cur][interval] = amount
    offered = set(clean["inr"]) | set(clean["usd"])
    if not offered:
        raise VhealthError(422, "invalid_prices", "Set a price for at least one of monthly, quarterly or yearly")
    for interval in sorted(offered, key=INTERVALS.index):
        missing = [c.upper() for c in CURRENCIES if interval not in clean[c]]
        if missing:
            raise VhealthError(422, "invalid_prices", f"The {interval}ly price needs {' and '.join(missing)} too")
    return clean


def validate_limits(limits: dict[str, Any]) -> dict[str, Any]:
    """Check limit values against the catalog (non-negative integers or null for unlimited); raises VhealthError(422)."""
    from app.core.limits import LIMITS
    unknown = set(limits) - set(LIMITS) - {"overage"}
    if unknown:
        raise VhealthError(422, "invalid_limits", f"Unknown limit: {', '.join(sorted(unknown))}")
    for key, value in limits.items():
        if key == "overage":
            continue
        if value is not None and (not isinstance(value, int) or isinstance(value, bool) or value < 0):
            raise VhealthError(422, "invalid_limits", f"{key} must be a whole number of 0 or more, or unlimited")
    return limits


def validate_features(features: dict[str, Any]) -> dict[str, bool]:
    """Check feature flags against the catalog (booleans); raises VhealthError(422)."""
    from app.core.limits import FEATURES
    unknown = set(features) - set(FEATURES)
    if unknown:
        raise VhealthError(422, "invalid_features", f"Unknown feature: {', '.join(sorted(unknown))}")
    return {k: bool(v) for k, v in features.items()}


def save_version(
    platform_db: Session, pv: PlanVersion, limits: dict[str, Any], features: dict[str, Any],
    trial_days: int, prices: dict[str, dict[str, int | None]],
) -> PlanVersion:
    """Replace a version's limits, features, trial and prices; refused once anyone subscribed to it."""
    used = version_subscriber_count(platform_db, pv.id)
    if used:
        raise VhealthError(409, "version_in_use",
                           f"Version {pv.version} is used by {used} subscription{'s' if used != 1 else ''}. Create a new version to change it.",
                           details={"subscriptions": used})
    if trial_days < 0 or trial_days > 365:
        raise VhealthError(422, "invalid_trial", "Trial days must be between 0 and 365")
    grid = validate_price_grid(prices)
    pv.limits_json = validate_limits(limits)
    pv.features_json = validate_features(features)
    pv.trial_days = trial_days
    platform_db.query(PlanPrice).filter(PlanPrice.plan_version_id == pv.id).delete()
    for cur, by_interval in grid.items():
        for interval, amount in by_interval.items():
            platform_db.add(PlanPrice(plan_version_id=pv.id, provider="manual", currency=cur,
                                      interval=interval, unit_amount=amount, active=True))
    platform_db.commit()
    platform_db.refresh(pv)
    return pv


def copy_latest_version(platform_db: Session, plan: Plan) -> PlanVersion:
    """New draft version pre-filled from the plan's latest version (limits, features, trial, prices)."""
    latest = platform_db.query(PlanVersion).filter(PlanVersion.plan_id == plan.id).order_by(PlanVersion.version.desc()).first()
    pv = create_plan_version(platform_db, plan.id, dict(latest.limits_json or {}) if latest else {},
                             dict(latest.features_json or {}) if latest else {}, latest.trial_days if latest else 0)
    if latest:
        for cur, by_interval in price_grid(platform_db, latest.id).items():
            for interval, amount in by_interval.items():
                platform_db.add(PlanPrice(plan_version_id=pv.id, provider="manual", currency=cur,
                                          interval=interval, unit_amount=amount, active=True))
        platform_db.commit()
    return pv


def plan_in_use(platform_db: Session, plan: Plan) -> int:
    """How many subscriptions use any version of the plan."""
    from app.models.billing import Subscription
    version_ids = [v.id for v in platform_db.query(PlanVersion.id).filter(PlanVersion.plan_id == plan.id)]
    if not version_ids:
        return 0
    return platform_db.query(Subscription).filter(Subscription.plan_version_id.in_(version_ids)).count()


def delete_plan(platform_db: Session, plan: Plan) -> None:
    """Delete a plan nobody ever subscribed to or ordered, with its versions and prices.

    Anything with money attached is archived, never deleted: raises VhealthError(409, "plan_in_use") when a
    subscription or order uses it (make it inactive instead).
    """
    from app.models.billing import Order
    used = plan_in_use(platform_db, plan)
    version_ids = [v.id for v in platform_db.query(PlanVersion.id).filter(PlanVersion.plan_id == plan.id)]
    orders = platform_db.query(Order).filter(Order.plan_version_id.in_(version_ids)).count() if version_ids else 0
    if used or orders:
        what = f"{used} subscription{'s' if used != 1 else ''}" if used else f"{orders} order{'s' if orders != 1 else ''}"
        raise VhealthError(409, "plan_in_use", f"{plan.name} has {what}. Make it inactive instead.",
                           details={"subscriptions": used, "orders": orders})
    plan.current_version_id = None
    platform_db.flush()
    for pv in platform_db.query(PlanVersion).filter(PlanVersion.plan_id == plan.id).all():
        platform_db.query(PlanPrice).filter(PlanPrice.plan_version_id == pv.id).delete()
        platform_db.delete(pv)
    platform_db.flush()  # versions before the plan, so the FK cascade doesn't race the ORM delete
    platform_db.delete(plan)
    platform_db.commit()


def update_plan(platform_db: Session, plan: Plan, *, name: str | None = None, status: str | None = None,
                visibility: str | None = None, allowed_emails: list[str] | None = None) -> Plan:
    """Rename a plan, sell or stop selling it, or make it public/private with allowed emails."""
    if status is not None:
        if status not in ("active", "inactive"):
            raise VhealthError(422, "invalid_status", "Status must be active or inactive")
        if status == "active" and plan.current_version_id is None:
            raise VhealthError(409, "no_published_version", "Publish a version before making the plan active")
        plan.status = status
    if visibility is not None:
        if visibility not in ("public", "private"):
            raise VhealthError(422, "invalid_visibility", "Visibility must be public or private")
        plan.visibility = visibility
    if allowed_emails is not None:
        plan.allowed_emails_json = sorted({e.strip().lower() for e in allowed_emails if e.strip()})
    if name is not None:
        plan.name = name
    platform_db.commit()
    platform_db.refresh(plan)
    return plan


def plan_available_to(plan: Plan, email: str | None) -> bool:
    """Sold to this person: active, and public or listed for them when private."""
    if plan.status != "active":
        return False
    return plan.visibility != "private" or (email or "").lower() in (plan.allowed_emails_json or [])


def version_out(platform_db: Session, plan: Plan, pv: PlanVersion) -> dict[str, Any]:
    """A plan version for the admin editor: prices, limits, features, subscriber count and whether it's locked."""
    grid = price_grid(platform_db, pv.id)
    used = version_subscriber_count(platform_db, pv.id)
    return {
        "id": pv.id, "version": pv.version, "status": pv.status,
        "current": plan.current_version_id == pv.id,
        "published_at": pv.published_at.isoformat() if pv.published_at else None,
        "trial_days": pv.trial_days,
        "limits": pv.limits_json or {}, "features": pv.features_json or {},
        "prices": grid,
        "inr_gst": {i: dict(zip(("base", "gst"), gst_split(a))) for i, a in grid.get("inr", {}).items()},
        "subscriptions": used, "locked": used > 0,
    }


def plan_out(platform_db: Session, plan: Plan, *, with_versions: bool = False) -> dict[str, Any]:
    """A plan for the admin site, optionally with all its versions."""
    out = {
        "id": plan.id, "code": plan.code, "name": plan.name, "audience": plan.audience,
        "status": plan.status, "visibility": plan.visibility,
        "allowed_emails": plan.allowed_emails_json or [],
        "current_version_id": plan.current_version_id,
        "subscriptions": plan_in_use(platform_db, plan),
    }
    if plan.current_version_id:
        out["prices"] = price_grid(platform_db, plan.current_version_id)
    if with_versions:
        versions = platform_db.query(PlanVersion).filter(PlanVersion.plan_id == plan.id).order_by(PlanVersion.version.desc()).all()
        out["versions"] = [version_out(platform_db, plan, v) for v in versions]
    return out
