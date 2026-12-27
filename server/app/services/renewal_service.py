"""Renewals, the end of a paid period, and subscriptions an admin adds.

Every subscription is prepaid for one period and nothing charges automatically:

- **Renewal order:** ``RENEWAL_NOTICE`` (3 days) before an active subscription's period ends, the
  worker creates a renewal order and emails the organization's owner, admins and billing members a
  link to pay it. Its price is the plan's *latest* version for the same interval and currency, so price
  changes reach renewals. No coupon is applied; a customer with a coupon renews from Billing instead
  (a checkout for the same plan, checkout_service), which replaces this order.
- **Paid:** the subscription is extended by one period from its old end date (order_service.fulfill).
- **Unpaid at the end:** the subscription ends and the organization is on Free. A renewal waiting for
  an admin to approve its payment keeps the subscription active until the decision.
- **Admin grant:** an admin can put any organization on a plan for one period, with the amount
  received offline or nothing (:func:`admin_grant`).
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.errors import VhealthError
from app.core.security import ensure_utc, utcnow
from app.models.billing import Order, Subscription
from app.models.organization import Organization, OrganizationMember
from app.models.platform import User
from app.models.pricing import Plan, PlanPrice, PlanVersion
from app.services import audit_service, billing_service, email_service, order_service, pricing_service
from app.services.checkout_service import subscription_plan_code
from app.services.organization_service import BILLING_ROLES

logger = logging.getLogger(__name__)

RENEWAL_NOTICE = timedelta(days=3)  # renewal orders are created and emailed this long before a period ends


# --- Who to bill and email ---

def billing_contacts(platform_db: Session, owner_type: str, owner_id: int) -> list[User]:
    """People who manage the owner's billing: an organization's owner, admins and billing members; or the user themself."""
    if owner_type == "user":
        user = platform_db.query(User).filter(User.id == owner_id).first()
        return [user] if user else []
    rows = platform_db.query(User, OrganizationMember.role).join(
        OrganizationMember, OrganizationMember.user_id == User.id).filter(
        OrganizationMember.org_id == owner_id, OrganizationMember.status == "active",
        OrganizationMember.role.in_(BILLING_ROLES),
    ).all()
    return [user for user, role in sorted(rows, key=lambda r: (BILLING_ROLES.index(r[1]), r[0].id))]


def _buyer(platform_db: Session, owner_type: str, owner_id: int) -> User | None:
    """Who an order made for the owner is in the name of: the last buyer if they still manage billing, else the first billing contact."""
    contacts = billing_contacts(platform_db, owner_type, owner_id)
    last = platform_db.query(Order.user_id).filter(
        Order.owner_type == owner_type, Order.owner_id == owner_id, Order.status == "paid",
    ).order_by(Order.paid_at.desc()).first()
    return next((u for u in contacts if last and u.id == last[0]), contacts[0] if contacts else None)


def _owner_name_country(platform_db: Session, owner_type: str, owner_id: int) -> tuple[str, str | None]:
    """The owner's display name and billing country, for the order snapshot."""
    if owner_type == "organization":
        org = platform_db.query(Organization).filter(Organization.id == owner_id).first()
        return (org.name, org.billing_country) if org else (f"Organization {owner_id}", None)
    user = platform_db.query(User).filter(User.id == owner_id).first()
    return (user.full_name or user.email if user else f"User {owner_id}"), None


def _email(platform_db: Session, owner_type: str, owner_id: int, subject: str, body: str, template: str) -> None:
    """Queue the same email to every billing contact of the owner."""
    for user in billing_contacts(platform_db, owner_type, owner_id):
        email_service.queue_email(platform_db, user.email, subject, body, template=template)


# --- Prices ---

def latest_price(platform_db: Session, plan: Plan, interval: str, currency: str) -> tuple[PlanVersion, PlanPrice]:
    """The plan's current version and its price for this interval and currency.

    Raises:
        VhealthError(404): the plan has no published version, or it doesn't sell this interval.
    """
    pv = platform_db.query(PlanVersion).filter(PlanVersion.id == plan.current_version_id).first() \
        if plan.current_version_id else None
    if pv is None:
        raise VhealthError(404, "not_found", "Plan has no published version")
    return pv, pricing_service.choose_price(platform_db, pv, interval, currency)


def renew_prices(platform_db: Session, sub: Subscription) -> dict[str, int]:
    """What renewing costs now, per interval, in the subscription's currency (the plan's latest version)."""
    pv = platform_db.query(PlanVersion).filter(PlanVersion.id == sub.plan_version_id).first()
    plan = platform_db.query(Plan).filter(Plan.id == pv.plan_id).first() if pv else None
    if plan is None or plan.current_version_id is None:
        return {}
    return pricing_service.price_grid(platform_db, plan.current_version_id).get(sub.currency, {})


# --- Worker jobs ---

def create_renewals(platform_db: Session, now: datetime | None = None) -> int:
    """Worker job: create and email a renewal order for each active subscription ending within RENEWAL_NOTICE.

    One per period: skipped when the owner already has an open order (they're paying another way),
    or a renewal for this subscription was already created in this notice window.

    Returns:
        How many renewal orders were created.
    """
    now = now or utcnow()
    due = platform_db.query(Subscription).filter(
        Subscription.status == "active", Subscription.current_period_end.isnot(None),
        Subscription.current_period_end > now, Subscription.current_period_end <= now + RENEWAL_NOTICE,
    ).all()
    created = 0
    for sub in due:
        if platform_db.query(Order.id).filter(
            Order.owner_type == sub.owner_type, Order.owner_id == sub.owner_id,
            Order.status.in_(order_service.OPEN_STATUSES),
        ).first():
            continue
        window_start = ensure_utc(sub.current_period_end) - RENEWAL_NOTICE
        if platform_db.query(Order.id).filter(
            Order.renews_subscription_id == sub.id, Order.created_at >= window_start,
        ).first():
            continue
        try:
            order = _renewal_order(platform_db, sub)
        except VhealthError as exc:  # plan withdrawn or interval no longer sold: the period simply ends
            logger.warning("No renewal for subscription %s: %s", sub.id, exc.message)
            continue
        created += 1
        _email_renewal(platform_db, sub, order)
    return created


def _renewal_order(platform_db: Session, sub: Subscription) -> Order:
    """Create the renewal order for a subscription at its plan's latest price (same interval if still sold). ₹0 is paid at once."""
    pv_now = platform_db.query(PlanVersion).filter(PlanVersion.id == sub.plan_version_id).first()
    plan = platform_db.query(Plan).filter(Plan.id == pv_now.plan_id).first() if pv_now else None
    if plan is None:
        raise VhealthError(404, "not_found", "Plan not found")
    buyer = _buyer(platform_db, sub.owner_type, sub.owner_id)
    if buyer is None:
        raise VhealthError(404, "not_found", "Nobody manages billing for this owner")
    intervals = [sub.interval] + [i for i in pricing_service.INTERVALS if i != sub.interval]
    for interval in intervals:
        try:
            pv, price = latest_price(platform_db, plan, interval, sub.currency)
            break
        except VhealthError:
            continue
    else:
        raise VhealthError(404, "not_found", "The plan no longer has a price")
    name, country = _owner_name_country(platform_db, sub.owner_type, sub.owner_id)
    order = order_service.create(
        platform_db, owner_type=sub.owner_type, owner_id=sub.owner_id, owner_name=name, country=country,
        user=buyer, plan=plan, pv=pv, price=price, amount=price.unit_amount, renews=sub,
    )
    if order.amount == 0:
        order_service.fulfill(platform_db, order, order_service.FREE_METHOD)
    return order


def _email_renewal(platform_db: Session, sub: Subscription, order: Order) -> None:
    """Tell the billing contacts their plan ends soon, with the renewal order to pay."""
    base = get_settings().console_base_url
    plan = order.snapshot_json["plan"]["name"]
    ends = f"{ensure_utc(sub.current_period_end):%d %b %Y}"
    if order.status == "paid":
        _email(platform_db, sub.owner_type, sub.owner_id, f"{plan} renewed",
               f"{plan} has been renewed at no charge and is active until "
               f"{ensure_utc(sub.current_period_end):%d %b %Y}.\n\nBilling: {base}/billing", "renewal_paid")
        return
    _email(platform_db, sub.owner_type, sub.owner_id, f"Renew {plan} before {ends}",
           f"{order.snapshot_json['owner']['name']}'s {plan} plan ends on {ends}.\n\n"
           f"Renewal for one {order.interval}: {order_service.money(order.amount, order.currency)}"
           f"{' (GST included)' if order.currency == 'inr' else ''}.\n"
           f"Pay here: {base}/billing/orders/{order.id}\n\n"
           f"Have a coupon? Renew from {base}/billing and enter it there.\n"
           f"If it isn't paid by {ends}, the organization moves to the Free plan.", "renewal_due")


def end_lapsed(platform_db: Session, now: datetime | None = None) -> int:
    """Worker job: active subscriptions past their period end drop to Free (status canceled).

    A subscription whose renewal is waiting for an admin to approve the payment stays active until then.

    Returns:
        How many subscriptions ended.
    """
    now = now or utcnow()
    lapsed = platform_db.query(Subscription).filter(
        Subscription.status == "active", Subscription.current_period_end.isnot(None),
        Subscription.current_period_end <= now,
    ).all()
    ended = 0
    for sub in lapsed:
        if platform_db.query(Order.id).filter(
            Order.renews_subscription_id == sub.id, Order.status == "awaiting_approval",
        ).first():
            continue
        sub.status, sub.ended_at = "canceled", now
        ended += 1
        pv = platform_db.query(PlanVersion).filter(PlanVersion.id == sub.plan_version_id).first()
        plan = platform_db.query(Plan).filter(Plan.id == pv.plan_id).first() if pv else None
        name = plan.name if plan else "Your plan"
        _email(platform_db, sub.owner_type, sub.owner_id, f"{name} has ended",
               f"{name} ended on {ensure_utc(sub.current_period_end):%d %b %Y} and the organization is now on "
               f"the Free plan. Choose a plan again at {get_settings().console_base_url}/billing.", "plan_ended")
    if ended:
        platform_db.commit()
    return ended


# --- Admin ---

def admin_grant(platform_db: Session, org: Organization, plan_code: str, interval: str, amount_received: int,
                admin: User, note: str = "") -> tuple[Order, Subscription]:
    """An admin puts an organization on a plan for one period, recorded as a paid order.

    Same plan as the organization's active subscription: extends it by one period. Otherwise the new
    subscription replaces any live one (a trial or another plan) from now. ``amount_received`` is what
    the customer paid outside the platform (0 = complimentary); the order keeps it for invoicing.

    Raises:
        VhealthError(404): unknown plan or interval. VhealthError(409, "payment_pending"): a payment is
            waiting for approval; decide it first. VhealthError(422): a negative amount.
    """
    if amount_received < 0:
        raise VhealthError(422, "invalid_amount", "Amount received can't be negative")
    if order_service.awaiting_approval(platform_db, "organization", org.id):
        raise VhealthError(409, "payment_pending", "This organization has a payment waiting for approval; decide it first")
    plan = platform_db.query(Plan).filter(Plan.code == plan_code, Plan.audience == "developer").first()
    if plan is None:
        raise VhealthError(404, "not_found", "Plan not found")
    if interval not in pricing_service.INTERVALS:
        raise VhealthError(422, "invalid_interval", "Interval must be month, quarter or year")
    pv, price = latest_price(platform_db, plan, interval, "inr" if org.billing_country == "IN" else "usd")
    live = billing_service.get_subscription(platform_db, "organization", org.id)
    renews = live if live is not None and live.status == "active" \
        and subscription_plan_code(platform_db, live) == plan.code else None
    buyer = _buyer(platform_db, "organization", org.id) or admin
    order_service.cancel_pending(platform_db, "organization", org.id)
    order = order_service.create(
        platform_db, owner_type="organization", owner_id=org.id, owner_name=org.name, country=org.billing_country,
        user=buyer, plan=plan, pv=pv, price=price, amount=amount_received, renews=renews,
    )
    sub = order_service.fulfill(platform_db, order, order_service.ADMIN_METHOD)
    order.decided_by_user_id, order.decided_at, order.decision_note = admin.id, utcnow(), note.strip()[:2000] or None
    audit_service.record(platform_db, "user", admin.id, "subscription_granted", target_type="organization",
                         target_id=org.id, after={"order_id": order.id, "subscription_id": sub.id, "plan": plan.code,
                                                  "interval": interval, "amount": amount_received})
    until = f"{ensure_utc(sub.current_period_end):%d %b %Y}"
    _email(platform_db, "organization", org.id, f"{org.name} is on {plan.name}",
           f"{org.name} is on {plan.name} until {until}." + (f"\n\n{note.strip()}" if note.strip() else "")
           + f"\n\nBilling: {get_settings().console_base_url}/billing", "subscription_granted")
    return order, sub


def subscription_row(platform_db: Session, sub: Subscription) -> dict[str, Any]:
    """A subscription for the admin list: owner name, plan, status and dates."""
    pv = platform_db.query(PlanVersion).filter(PlanVersion.id == sub.plan_version_id).first()
    plan = platform_db.query(Plan).filter(Plan.id == pv.plan_id).first() if pv else None
    name, _ = _owner_name_country(platform_db, sub.owner_type, sub.owner_id)
    return {
        "id": sub.id, "owner_type": sub.owner_type, "owner_id": sub.owner_id, "owner_name": name,
        "status": sub.status, "plan_version_id": sub.plan_version_id,
        "plan_code": plan.code if plan else None, "plan_name": plan.name if plan else None,
        "plan_version": pv.version if pv else None,
        "currency": sub.currency, "interval": sub.interval, "unit_amount": sub.unit_amount,
        "trial_ends_at": order_service.iso(sub.trial_ends_at),
        "current_period_end": order_service.iso(sub.current_period_end),
    }
