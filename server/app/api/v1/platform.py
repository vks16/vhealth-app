"""Platform admin API (/api/v1/platform): plans and versions, pricing publication, coupons and settings.

Every route requires a platform role (``require_platform_role``); reads need readonly, writes need admin.
"""
from __future__ import annotations


from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import get_platform_db, require_platform_role
from app.core.errors import VhealthError
from app.services import pricing_service, settings_service, audit_service

router = APIRouter(prefix="/platform", tags=["platform"])


# --- Plans ---

class CreatePlanRequest(BaseModel):
    """Create a plan: code, name and audience (developer or personal)."""
    code: str = Field(min_length=1, max_length=32)
    name: str = Field(min_length=1, max_length=100)
    audience: str = "developer"


class CreatePlanVersionRequest(BaseModel):
    """Add a version with limits, features and trial days."""
    limits: dict = {}
    features: dict = {}
    trial_days: int = 0


class AddPriceRequest(BaseModel):
    """Add a price to a version (minor units)."""
    provider: str = "manual"
    currency: str = "usd"
    interval: str = "month"
    unit_amount: int = 0
    provider_price_id: str | None = None


@router.post("/plans")
def create_plan(
    payload: CreatePlanRequest,
    ctx=Depends(require_platform_role("platform_admin")),
    platform_db: Session = Depends(get_platform_db),
):
    """Create a draft plan."""
    if payload.audience not in ("developer", "personal"):
        raise VhealthError(422, "invalid_audience", "Audience must be developer or personal")
    plan = pricing_service.create_plan(platform_db, payload.code, payload.name, payload.audience)
    pricing_service.create_plan_version(platform_db, plan.id, {}, {}, 0)  # first draft to edit
    audit_service.record(platform_db, "user", ctx.user.id, "plan_created", target_type="plan", target_id=plan.id,
                         after={"code": plan.code, "audience": plan.audience})
    return pricing_service.plan_out(platform_db, plan, with_versions=True)


@router.get("/plan-catalog")
def plan_catalog(ctx=Depends(require_platform_role("platform_readonly"))):
    """What the plan editor offers: limit keys, feature switches, intervals, currencies, GST rate."""
    from app.core.limits import FEATURES, LIMITS
    return {
        "limits": [{"key": k, "label": label, "default": default} for k, (label, default) in LIMITS.items()],
        "features": [{"key": k, "label": label} for k, label in FEATURES.items()],
        "intervals": list(pricing_service.INTERVALS),
        "currencies": list(pricing_service.CURRENCIES),
        "gst_rate_percent": pricing_service.gst_rate_percent(),
    }


@router.get("/plans")
def list_plans(
    ctx=Depends(require_platform_role("platform_readonly")),
    platform_db: Session = Depends(get_platform_db),
):
    """Every plan with status, visibility, prices and subscription count."""
    from app.models.pricing import Plan
    plans = platform_db.query(Plan).order_by(Plan.audience, Plan.id).all()
    return [pricing_service.plan_out(platform_db, p) for p in plans]


def _plan_or_404(platform_db: Session, plan_id: int):
    """The plan with this id, or 404."""
    from app.models.pricing import Plan
    plan = platform_db.query(Plan).filter(Plan.id == plan_id).first()
    if plan is None:
        raise VhealthError(404, "not_found", "Plan not found")
    return plan


def _version_or_404(platform_db: Session, version_id: int):
    """The plan version with this id, or 404."""
    from app.models.pricing import PlanVersion
    pv = platform_db.query(PlanVersion).filter(PlanVersion.id == version_id).first()
    if pv is None:
        raise VhealthError(404, "not_found", "Plan version not found")
    return pv


@router.get("/plans/{plan_id}")
def get_plan(
    plan_id: int,
    ctx=Depends(require_platform_role("platform_readonly")),
    platform_db: Session = Depends(get_platform_db),
):
    """One plan with all its versions."""
    return pricing_service.plan_out(platform_db, _plan_or_404(platform_db, plan_id), with_versions=True)


class UpdatePlanRequest(BaseModel):
    """Rename a plan, change status or visibility, or set allowed emails."""
    name: str | None = Field(default=None, min_length=1, max_length=100)
    status: str | None = None
    visibility: str | None = None
    allowed_emails: list[str] | None = Field(default=None, max_length=500)


@router.patch("/plans/{plan_id}")
def update_plan(
    plan_id: int,
    payload: UpdatePlanRequest,
    ctx=Depends(require_platform_role("platform_admin")),
    platform_db: Session = Depends(get_platform_db),
):
    """Edit a plan's settings (audited)."""
    plan = _plan_or_404(platform_db, plan_id)
    before = {"name": plan.name, "status": plan.status, "visibility": plan.visibility,
              "allowed_emails": len(plan.allowed_emails_json or [])}
    pricing_service.update_plan(platform_db, plan, name=payload.name, status=payload.status,
                                visibility=payload.visibility, allowed_emails=payload.allowed_emails)
    audit_service.record(platform_db, "user", ctx.user.id, "plan_updated", target_type="plan", target_id=plan.id,
                         before=before, after={"name": plan.name, "status": plan.status, "visibility": plan.visibility,
                                               "allowed_emails": len(plan.allowed_emails_json or [])})
    return pricing_service.plan_out(platform_db, plan, with_versions=True)


@router.delete("/plans/{plan_id}", status_code=204)
def delete_plan(
    plan_id: int,
    ctx=Depends(require_platform_role("platform_admin")),
    platform_db: Session = Depends(get_platform_db),
):
    """Delete a plan nobody ever subscribed to (audited)."""
    plan = _plan_or_404(platform_db, plan_id)
    code = plan.code
    pricing_service.delete_plan(platform_db, plan)
    audit_service.record(platform_db, "user", ctx.user.id, "plan_deleted", target_type="plan", target_id=plan_id,
                         before={"code": code})


class SaveVersionRequest(BaseModel):
    """A version's full editor contents: prices, limits, features and trial days."""
    limits: dict = {}
    features: dict = {}
    trial_days: int = 0
    prices: dict[str, dict[str, int | None]] = {}


@router.put("/plans/versions/{version_id}")
def save_plan_version(
    version_id: int,
    payload: SaveVersionRequest,
    ctx=Depends(require_platform_role("platform_admin")),
    platform_db: Session = Depends(get_platform_db),
):
    """Save a version from the editor; refused (409) once anyone uses it."""
    pv = _version_or_404(platform_db, version_id)
    pricing_service.save_version(platform_db, pv, payload.limits, payload.features, payload.trial_days, payload.prices)
    audit_service.record(platform_db, "user", ctx.user.id, "plan_version_saved", target_type="plan_version",
                         target_id=pv.id, after={"plan_id": pv.plan_id, "version": pv.version})
    return pricing_service.plan_out(platform_db, _plan_or_404(platform_db, pv.plan_id), with_versions=True)


@router.post("/plans/{plan_id}/versions/copy")
def copy_plan_version(
    plan_id: int,
    ctx=Depends(require_platform_role("platform_admin")),
    platform_db: Session = Depends(get_platform_db),
):
    """Start a new draft version copied from the latest one."""
    plan = _plan_or_404(platform_db, plan_id)
    pv = pricing_service.copy_latest_version(platform_db, plan)
    audit_service.record(platform_db, "user", ctx.user.id, "plan_version_created", target_type="plan_version",
                         target_id=pv.id, after={"plan_id": plan.id, "version": pv.version})
    return pricing_service.plan_out(platform_db, plan, with_versions=True)


@router.delete("/plans/versions/{version_id}", status_code=204)
def delete_plan_version(
    version_id: int,
    ctx=Depends(require_platform_role("platform_admin")),
    platform_db: Session = Depends(get_platform_db),
):
    """Delete an unused draft version."""
    from app.models.pricing import PlanPrice
    pv = _version_or_404(platform_db, version_id)
    if pv.status != "draft":
        raise VhealthError(409, "version_published", "Only unpublished drafts can be deleted")
    platform_db.query(PlanPrice).filter(PlanPrice.plan_version_id == pv.id).delete()
    platform_db.delete(pv)
    platform_db.commit()
    audit_service.record(platform_db, "user", ctx.user.id, "plan_version_deleted", target_type="plan_version",
                         target_id=version_id)


@router.post("/plans/{plan_id}/versions")
def create_plan_version(
    plan_id: int,
    payload: CreatePlanVersionRequest,
    ctx=Depends(require_platform_role("platform_admin")),
    platform_db: Session = Depends(get_platform_db),
):
    """Add a version from raw limits/features (used by scripts)."""
    pv = pricing_service.create_plan_version(platform_db, plan_id, payload.limits, payload.features, payload.trial_days)
    return {"id": pv.id, "plan_id": pv.plan_id, "version": pv.version, "status": pv.status}


@router.post("/plans/versions/{version_id}/prices")
def add_plan_price(
    version_id: int,
    payload: AddPriceRequest,
    ctx=Depends(require_platform_role("platform_admin")),
    platform_db: Session = Depends(get_platform_db),
):
    """Add a price to a version (used by scripts)."""
    price = pricing_service.add_plan_price(
        platform_db, version_id, payload.provider, payload.currency,
        payload.interval, payload.unit_amount, payload.provider_price_id,
    )
    return {"id": price.id, "plan_version_id": price.plan_version_id, "currency": price.currency,
            "interval": price.interval, "unit_amount": price.unit_amount, "provider": price.provider}


@router.post("/plans/versions/{version_id}/publish")
def publish_plan_version(
    version_id: int,
    ctx=Depends(require_platform_role("platform_admin")),
    platform_db: Session = Depends(get_platform_db),
):
    """Make a version the plan's live one (audited)."""
    pv = pricing_service.publish_plan_version(platform_db, version_id, ctx.user.id)
    audit_service.record(platform_db, "user", ctx.user.id, "plan_version_published",
                        target_type="plan_version", target_id=version_id)
    return {"id": pv.id, "status": pv.status, "published_at": pv.published_at.isoformat() if pv.published_at else None}


@router.post("/pricing/publish")
def publish_pricing(
    ctx=Depends(require_platform_role("platform_admin")),
    platform_db: Session = Depends(get_platform_db),
):
    """Snapshot active public plans for /public/pricing and ask the website to rebuild (audited)."""
    pub = pricing_service.create_pricing_publication(platform_db, ctx.user.id)
    pricing_service.dispatch_pricing_published(pub)
    audit_service.record(platform_db, "user", ctx.user.id, "pricing_published",
                        target_type="pricing_publication", target_id=pub.id)
    return {"id": pub.id, "version": pub.version, "hash": pub.hash,
            "published_at": pub.published_at.isoformat() if pub.published_at else None}


# --- Coupons ---

class CouponSettings(BaseModel):
    """A coupon's rules as the admin form sends them (validated by coupon_service.validate_settings)."""
    discount_type: str  # percent | amount
    percent_off: int | None = None
    max_discount: int | None = None  # minor units; cap for percent coupons
    amount_off: int | None = None  # minor units
    currency: str  # inr | usd; the coupon works only on orders in this currency
    applies_to_plan_ids: list[int] = []
    max_redemptions: int | None = None  # total uses; None = unlimited
    max_per_customer: int = 1
    new_customers_only: bool = False
    expires_at: str | None = None  # ISO datetime of the last moment it works
    allowed_user_ids: list[int] = Field(default=[], max_length=1000)


class CreateCouponRequest(CouponSettings):
    """Create a coupon: code, name and its rules."""
    code: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=200)


class UpdateCouponRequest(BaseModel):
    """Rename a coupon, turn it on/off or replace its rules."""
    name: str | None = Field(default=None, min_length=1, max_length=200)
    status: str | None = None
    settings: CouponSettings | None = None


def _coupon_or_404(platform_db: Session, coupon_id: int):
    """The coupon with this id, or 404."""
    from app.models.pricing import Coupon
    coupon = platform_db.query(Coupon).filter(Coupon.id == coupon_id).first()
    if coupon is None:
        raise VhealthError(404, "not_found", "Coupon not found")
    return coupon


@router.get("/coupons")
def list_coupons(
    ctx=Depends(require_platform_role("platform_readonly")),
    platform_db: Session = Depends(get_platform_db),
):
    """Every coupon with its rules and use count."""
    from app.models.pricing import Coupon
    from app.services import coupon_service
    return [coupon_service.coupon_out(platform_db, c) for c in platform_db.query(Coupon).order_by(Coupon.id.desc()).all()]


@router.post("/coupons")
def create_coupon(
    payload: CreateCouponRequest,
    ctx=Depends(require_platform_role("platform_admin")),
    platform_db: Session = Depends(get_platform_db),
):
    """Create an active coupon (audited)."""
    from app.services import coupon_service
    settings = payload.model_dump(exclude={"code", "name"})
    coupon = coupon_service.create(platform_db, payload.code, payload.name, settings)
    audit_service.record(platform_db, "user", ctx.user.id, "coupon_created", target_type="coupon", target_id=coupon.id,
                         after={"code": coupon.code, "discount_type": payload.discount_type,
                                "percent_off": payload.percent_off, "amount_off": payload.amount_off,
                                "currency": payload.currency, "max_per_customer": payload.max_per_customer,
                                "allowed_users": len(payload.allowed_user_ids)})
    return coupon_service.coupon_out(platform_db, coupon, with_redemptions=True)


@router.get("/coupons/{coupon_id}")
def get_coupon(
    coupon_id: int,
    ctx=Depends(require_platform_role("platform_readonly")),
    platform_db: Session = Depends(get_platform_db),
):
    """One coupon with the list of who used it."""
    from app.services import coupon_service
    return coupon_service.coupon_out(platform_db, _coupon_or_404(platform_db, coupon_id), with_redemptions=True)


@router.patch("/coupons/{coupon_id}")
def update_coupon(
    coupon_id: int,
    payload: UpdateCouponRequest,
    ctx=Depends(require_platform_role("platform_admin")),
    platform_db: Session = Depends(get_platform_db),
):
    """Edit a coupon (affects new uses only; audited)."""
    from app.services import coupon_service
    coupon = _coupon_or_404(platform_db, coupon_id)
    before = {"name": coupon.name, "status": coupon.status}
    coupon_service.update(platform_db, coupon, name=payload.name, status=payload.status,
                          settings=payload.settings.model_dump() if payload.settings else None)
    audit_service.record(platform_db, "user", ctx.user.id, "coupon_updated", target_type="coupon", target_id=coupon.id,
                         before=before, after={"name": coupon.name, "status": coupon.status,
                                               "settings_changed": payload.settings is not None})
    return coupon_service.coupon_out(platform_db, coupon, with_redemptions=True)


@router.delete("/coupons/{coupon_id}", status_code=204)
def delete_coupon(
    coupon_id: int,
    ctx=Depends(require_platform_role("platform_admin")),
    platform_db: Session = Depends(get_platform_db),
):
    """Delete a coupon nobody used (audited)."""
    from app.services import coupon_service
    coupon = _coupon_or_404(platform_db, coupon_id)
    code = coupon.code
    coupon_service.delete(platform_db, coupon)
    audit_service.record(platform_db, "user", ctx.user.id, "coupon_deleted", target_type="coupon", target_id=coupon_id,
                         before={"code": code})


# --- Settings ---

@router.get("/settings")
def list_settings(
    ctx=Depends(require_platform_role("platform_readonly")),
    platform_db: Session = Depends(get_platform_db),
):
    """Every platform setting."""
    rows = platform_db.query(__import__("app.models.system", fromlist=["PlatformSetting"]).PlatformSetting).all()
    return [{"key": r.key, "value": r.value_json, "category": r.category, "is_public": r.is_public} for r in rows]


@router.get("/settings/{key}")
def get_setting(
    key: str,
    ctx=Depends(require_platform_role("platform_readonly")),
    platform_db: Session = Depends(get_platform_db),
):
    """One platform setting's value."""
    val = settings_service.get_setting(platform_db, key)
    return {"key": key, "value": val}


# Settings that only their own endpoint may write (it validates or guards the change).
DEDICATED_SETTINGS = {
    "maintenance.enabled": "PUT /api/v1/platform/maintenance",
    "billing.seller": "PUT /api/v1/platform/billing/seller",
}


@router.put("/settings/{key}")
def update_setting(
    key: str,
    payload: dict,
    ctx=Depends(require_platform_role("platform_admin")),
    platform_db: Session = Depends(get_platform_db),
):
    """Set a platform setting (versioned and audited).

    Settings with their own endpoint and checks are refused here so the checks can't be skipped:
    maintenance (the go-live guardrail) and the seller's billing details (validation).
    """
    if key in DEDICATED_SETTINGS:
        raise VhealthError(409, "use_dedicated_endpoint", f"Change {key} with {DEDICATED_SETTINGS[key]}")
    row = settings_service.set_setting(
        platform_db, key, payload.get("value", payload),
        value_type=payload.get("value_type", "string"),
        category=payload.get("category", "general"),
        description=payload.get("description"),
        is_public=payload.get("is_public", False),
        is_secret=payload.get("is_secret", False),
        changed_by=ctx.user.id,
        reason=payload.get("reason"),
    )
    audit_service.record(platform_db, "user", ctx.user.id, "setting_updated",
                        target_type="platform_setting", target_id=None,
                        before=None, after={"key": key, "value": payload.get("value")})
    return {"key": row.key, "value": row.value_json, "version": row.version}