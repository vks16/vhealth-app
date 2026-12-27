"""What an owner may use right now: limits and features from their plan, capped by the platform ceiling."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from sqlalchemy.orm import Session

from app.core.limits import CEILING_SETTING, effective_limits
from app.services import settings_service
from app.models.billing import Subscription
from app.models.pricing import Plan, PlanVersion
from app.models.platform import User


@dataclass
class Entitlements:
    """Resolved limits (None = unlimited) and features for an owner, and which plan they came from."""
    plan_code: str
    plan_version_id: int
    limits: dict[str, Any]
    features: dict[str, Any]
    trial_days: int
    overage_rates: dict[str, Any]


def _plan_entitlements(pv: PlanVersion, plan_code: str, ceiling: dict[str, Any] | None) -> Entitlements:
    """Entitlements from a plan version: catalog defaults, then the version's values, then the ceiling setting."""
    raw = pv.limits_json or {}
    return Entitlements(
        plan_code=plan_code,
        plan_version_id=pv.id,
        limits=effective_limits(raw, ceiling),
        features=pv.features_json or {},
        trial_days=pv.trial_days,
        overage_rates=raw.get("overage", {}),
    )


def resolve_entitlements(
    platform_db: Session,
    owner_type: str,
    owner_id: int,
) -> Entitlements:
    """The owner's plan entitlements.

    Plan = the live subscription's version; else the owner's free plan (a user's personal plan
    named by `plan_tier`, an organization's `dev_free`); else catalog defaults. Limits always
    contain every catalog key and are capped by the platform ceiling.
    """
    ceiling = settings_service.get_setting(platform_db, CEILING_SETTING, None)
    if not isinstance(ceiling, dict):
        ceiling = None

    sub = platform_db.query(Subscription).filter(
        Subscription.owner_type == owner_type,
        Subscription.owner_id == owner_id,
        Subscription.status.in_(["trialing", "active"]),
    ).order_by(Subscription.created_at.desc()).first()
    if sub is not None:
        pv = platform_db.query(PlanVersion).filter(PlanVersion.id == sub.plan_version_id).first()
        if pv is not None:
            plan = platform_db.query(Plan).filter(Plan.id == pv.plan_id).first()
            return _plan_entitlements(pv, plan.code if plan else "unknown", ceiling)

    if owner_type == "user":
        user = platform_db.query(User).filter(User.id == owner_id).first()
        code, audience = (user.plan_tier if user and user.plan_tier else "free"), "personal"
    else:
        code, audience = "dev_free", "developer"
    plan = platform_db.query(Plan).filter(Plan.code == code, Plan.audience == audience).first()
    if plan is not None and plan.current_version_id is not None:
        pv = platform_db.query(PlanVersion).filter(PlanVersion.id == plan.current_version_id).first()
        if pv is not None:
            return _plan_entitlements(pv, code, ceiling)

    return Entitlements(
        plan_code=code, plan_version_id=0, limits=effective_limits({}, ceiling),
        features={}, trial_days=0, overage_rates={},
    )


def is_premium(entitlements: Entitlements) -> bool:
    """Check if the plan includes server AI (Premium)."""
    features = entitlements.features or {}
    return features.get("server_ai", False) or entitlements.plan_code in ("premium", "scale", "enterprise")