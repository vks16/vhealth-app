"""Organization and personal checkout.

Choosing a plan either starts a card-free trial (the owner's first subscription to a plan with a
trial, and no coupon) or creates an order for one billing period at the order's price, coupon
already applied. The customer then pays the order (order_service); a zero-amount order (100%
coupon) is paid at once. Price: the plan's current version, the requested interval, and the owner's
currency (INR for billing country IN, else USD).

Choosing the plan an active subscription is already on is a renewal: the order extends that
subscription by one period of the chosen interval when paid. Renewals use the plan's
latest version and price, take a coupon like any order, and never start a trial.
"""
from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from app.core.errors import VhealthError
from app.models.billing import BillingAccount, Subscription
from app.models.organization import Organization
from app.models.platform import User
from app.models.pricing import Plan, PlanVersion
from app.services import billing_service, coupon_service, order_service, pricing_service
from app.services.order_service import LIVE_STATUSES


def start_org_checkout(
    platform_db: Session, org: Organization, user: User, plan_code: str, interval: str, coupon_code: str | None = None,
) -> dict[str, Any]:
    """Checkout for an organization (developer plans); see ``start_checkout``."""
    return start_checkout(
        platform_db, "organization", org.id, "developer", org.billing_country, org.name, user,
        plan_code, interval, coupon_code=coupon_code,
    )


def start_checkout(
    platform_db: Session, owner_type: str, owner_id: int, audience: str, country: str | None, name: str,
    user: User, plan_code: str, interval: str, coupon_code: str | None = None,
) -> dict[str, Any]:
    """Shared by org checkout (developer plans) and personal checkout (personal plans).

    Raises:
        VhealthError(409, "already_subscribed"): a different plan while one is active (support changes plans).
        VhealthError(409, "payment_pending"): an earlier payment is waiting for an admin.
    """
    existing = billing_service.get_subscription(platform_db, owner_type, owner_id)
    renews = None
    # A trial can be paid for (the order replaces it); the same plan again is a renewal; another plan goes through support.
    if existing is not None and existing.status in LIVE_STATUSES and existing.status != "trialing":
        if existing.status != "active" or subscription_plan_code(platform_db, existing) != plan_code:
            raise VhealthError(409, "already_subscribed",
                               "This organization already has a plan. You can renew it here; contact support to change it.")
        renews = existing
    if order_service.awaiting_approval(platform_db, owner_type, owner_id):
        raise VhealthError(409, "payment_pending", "We're still checking your last payment. You'll get an email once it's done.")
    if existing is not None and existing.status == "incomplete":
        existing.status = "canceled"  # abandoned provider checkout from before orders; start over
        platform_db.commit()

    plan = platform_db.query(Plan).filter(Plan.code == plan_code, Plan.audience == audience).first()
    # Private and inactive plans look the same as missing ones to everyone they aren't sold to;
    # an existing subscriber can always renew theirs.
    if plan is None or plan.current_version_id is None or (
            renews is None and not pricing_service.plan_available_to(plan, user.email)):
        raise VhealthError(404, "not_found", "Plan not found")
    if interval not in pricing_service.INTERVALS:
        raise VhealthError(422, "invalid_interval", "Interval must be month, quarter or year")
    pv = platform_db.query(PlanVersion).filter(PlanVersion.id == plan.current_version_id).first()
    pp = pricing_service.choose_price(platform_db, pv, interval, "inr" if country == "IN" else "usd")

    # Replace unpaid orders first, so their coupon use doesn't count against this checkout.
    # Flushed only: if this checkout is refused below, the request rolls back and they stay.
    order_service.cancel_pending(platform_db, owner_type, owner_id)
    coupon = cv = None
    amount = pp.unit_amount
    if coupon_code:
        coupon, cv = coupon_service.find_valid(platform_db, coupon_code, owner_type, owner_id, user, pp.currency)
        coupon_service.check_plan(platform_db, cv, plan)
        amount = coupon_service.discounted(pp.unit_amount, cv)

    first_time = platform_db.query(Subscription.id).filter(
        Subscription.owner_type == owner_type, Subscription.owner_id == owner_id).first() is None
    if pv.trial_days and first_time and cv is None:
        ba = platform_db.query(BillingAccount).filter(
            BillingAccount.owner_type == owner_type, BillingAccount.owner_id == owner_id
        ).first() or billing_service.create_billing_account(
            platform_db, owner_type, owner_id, "manual", billing_email=user.email, country=country)
        sub = billing_service.create_subscription(
            platform_db, owner_type, owner_id, pv.id, pp.id, ba.id, "manual", trial_days=pv.trial_days
        )
        return {"subscription_id": sub.id, "order_id": None, "status": sub.status, "plan_code": plan.code,
                "trial_ends_at": sub.trial_ends_at.isoformat() if sub.trial_ends_at else None}

    if amount > 0 and not order_service.methods_for(platform_db, pp.currency):
        raise VhealthError(503, "payments_not_configured", "Paid plans can't be bought yet. Try again later or contact support.")
    order = order_service.create(
        platform_db, owner_type=owner_type, owner_id=owner_id, owner_name=name, country=country, user=user,
        plan=plan, pv=pv, price=pp, amount=amount, coupon=coupon, cv=cv, renews=renews,
    )
    result = {"order_id": order.id, "subscription_id": None, "status": "pending", "plan_code": plan.code,
              "trial_ends_at": None, "coupon": coupon.code if coupon else None, "renewal": renews is not None}
    if amount == 0:  # 100% off: nothing to pay, active at once for one billing period
        sub = order_service.fulfill(platform_db, order, order_service.FREE_METHOD)
        result.update(subscription_id=sub.id, status=sub.status)
    return result


def subscription_plan_code(platform_db: Session, sub: Subscription) -> str | None:
    """The code of the plan a subscription is on (through its plan version)."""
    row = platform_db.query(Plan.code).join(PlanVersion, PlanVersion.plan_id == Plan.id).filter(
        PlanVersion.id == sub.plan_version_id).first()
    return row[0] if row else None
