"""Coupons: admin CRUD, the checks a customer's code must pass, and taking a use.

Rules:

- A coupon is in **one currency** (INR or USD) and only works on orders in that currency.
- Discount: a **percent** (optionally capped: "10% up to ₹50") or a **fixed amount** ("₹500 off").
- **One use = one order** (one billing period); one coupon per order.
- **Uses per customer** (default 1, can be raised). The customer is the account that is billed: the
  organization for developer plans (the person for personal plans), as in Stripe or Recurly. Each
  organization has its own subscription and pays separately, so each has its own allowance.
- Optional: total uses across everyone, specific plans, specific people (picked accounts: the
  person applying the code must be one of them), new customers only (the organization has never
  bought), last day it works.

A coupon's settings live on its current ``coupon_versions`` row and are edited in place; each use
(``coupon_redemptions`` row) keeps a snapshot of the discount it got, so later edits never change
what an existing customer received. A use is taken when an order is created and given back
(:func:`release`) if the payment is rejected or the order abandoned.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from sqlalchemy import update as sql_update
from sqlalchemy.orm import Session

from app.core.errors import VhealthError
from app.models.platform import User
from app.models.pricing import Coupon, CouponRedemption, CouponVersion, Plan, PlanPrice
from app.services.pricing_service import CURRENCIES

MAX_PER_CUSTOMER_LIMIT = 1000  # sanity bound for the "uses per customer" field


def _err(code: str, message: str) -> VhealthError:
    """A 422 error with a message shown to the admin or customer as is."""
    return VhealthError(422, code, message)


def _positive_int(value: Any) -> bool:
    """True for a real int above zero (bools are ints in Python, so they're excluded)."""
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def validate_settings(platform_db: Session, s: dict[str, Any]) -> dict[str, Any]:
    """Check coupon settings from the admin form and turn them into ``CouponVersion`` column values.

    Args:
        s: ``discount_type`` ("percent"/"amount"), ``percent_off``, ``max_discount`` (minor units, percent
            only), ``amount_off`` (minor units), ``currency`` ("inr"/"usd"), ``applies_to_plan_ids``,
            ``max_redemptions`` (total, None = unlimited), ``max_per_customer`` (default 1),
            ``new_customers_only``, ``expires_at`` (ISO datetime, None = never) and ``allowed_user_ids``.
    Returns:
        Column values ready to set on a ``CouponVersion``.
    Raises:
        VhealthError(422, "invalid_coupon"): with a message naming the problem.
    """
    currency = s.get("currency")
    if currency not in CURRENCIES:
        raise _err("invalid_coupon", "Choose the coupon's currency (INR or USD)")
    out: dict[str, Any] = {"currency": currency, "percent_off": None, "amount_off": None, "max_discount": None}
    kind = s.get("discount_type")
    if kind == "percent":
        pct = s.get("percent_off")
        if not _positive_int(pct) or pct > 100:
            raise _err("invalid_coupon", "Percent off must be a whole number from 1 to 100")
        cap = s.get("max_discount")
        if cap is not None and not _positive_int(cap):
            raise _err("invalid_coupon", "The maximum discount must be more than 0, or blank for no cap")
        out["percent_off"], out["max_discount"] = pct, cap
    elif kind == "amount":
        amount = s.get("amount_off")
        if not _positive_int(amount):
            raise _err("invalid_coupon", "Amount off must be more than 0")
        out["amount_off"] = amount
    else:
        raise _err("invalid_coupon", "Discount type must be percent or amount")
    out["discount_type"] = kind

    plan_ids = sorted(set(s.get("applies_to_plan_ids") or []))
    if plan_ids and platform_db.query(Plan).filter(Plan.id.in_(plan_ids)).count() != len(plan_ids):
        raise _err("invalid_coupon", "One of the chosen plans doesn't exist")
    out["applies_to_plan_ids_json"] = plan_ids

    total = s.get("max_redemptions")
    if total is not None and not _positive_int(total):
        raise _err("invalid_coupon", "Total uses must be 1 or more, or blank for unlimited")
    out["max_redemptions"] = total

    per_customer = s.get("max_per_customer", 1)
    if not _positive_int(per_customer) or per_customer > MAX_PER_CUSTOMER_LIMIT:
        raise _err("invalid_coupon", f"Uses per customer must be from 1 to {MAX_PER_CUSTOMER_LIMIT}")
    out["max_per_customer"] = per_customer
    out["new_customers_only"] = bool(s.get("new_customers_only"))

    expires = s.get("expires_at")
    if expires:
        try:
            when = datetime.fromisoformat(str(expires).replace("Z", "+00:00"))
        except ValueError as exc:
            raise _err("invalid_coupon", "The last day must be a date") from exc
        out["expires_at"] = when if when.tzinfo else when.replace(tzinfo=timezone.utc)
    else:
        out["expires_at"] = None

    user_ids = sorted(set(s.get("allowed_user_ids") or []))
    if user_ids and platform_db.query(User).filter(User.id.in_(user_ids)).count() != len(user_ids):
        raise _err("invalid_coupon", "One of the chosen people doesn't have an account")
    out["allowed_user_ids_json"] = user_ids
    return out


def _version_ids(platform_db: Session, coupon_id: int) -> list[int]:
    """Ids of every version of a coupon (uses are counted across all of them)."""
    return [v.id for v in platform_db.query(CouponVersion.id).filter(CouponVersion.coupon_id == coupon_id)]


def redemption_count(platform_db: Session, coupon: Coupon) -> int:
    """How many times a coupon is in use right now (held by unpaid orders, or paid)."""
    ids = _version_ids(platform_db, coupon.id)
    return platform_db.query(CouponRedemption).filter(CouponRedemption.coupon_version_id.in_(ids)).count() if ids else 0


def current_version(platform_db: Session, coupon: Coupon) -> CouponVersion | None:
    """The coupon's live settings row (None only for a half-created coupon)."""
    if coupon.current_version_id is None:
        return None
    return platform_db.query(CouponVersion).filter(CouponVersion.id == coupon.current_version_id).first()


def create(platform_db: Session, code: str, name: str, settings: dict[str, Any]) -> Coupon:
    """Create an active coupon. ``code`` is what customers type; it's stored upper-case and must be unique.

    Raises:
        VhealthError(409, "coupon_exists"); VhealthError(422, "invalid_coupon") for bad settings.
    """
    code = code.strip().upper()
    if not code.replace("-", "").replace("_", "").isalnum():
        raise _err("invalid_coupon", "Code may contain letters, numbers, dashes and underscores")
    if platform_db.query(Coupon).filter(Coupon.code == code).first():
        raise VhealthError(409, "coupon_exists", f"Coupon {code} already exists")
    clean = validate_settings(platform_db, settings)
    coupon = Coupon(code=code, name=name, status="active")
    platform_db.add(coupon)
    platform_db.flush()
    cv = CouponVersion(coupon_id=coupon.id, version=1, status="published", published_at=datetime.now(timezone.utc), **clean)
    platform_db.add(cv)
    platform_db.flush()
    coupon.current_version_id = cv.id
    platform_db.commit()
    platform_db.refresh(coupon)
    return coupon


def update(platform_db: Session, coupon: Coupon, *, name: str | None, status: str | None,
           settings: dict[str, Any] | None) -> Coupon:
    """Rename, turn on/off (``status`` "active"/"inactive") or change settings. Affects new uses only."""
    if status is not None:
        if status not in ("active", "inactive"):
            raise _err("invalid_coupon", "Status must be active or inactive")
        coupon.status = status
    if name is not None:
        coupon.name = name
    if settings is not None:
        cv = current_version(platform_db, coupon)
        for key, value in validate_settings(platform_db, settings).items():
            setattr(cv, key, value)
    platform_db.commit()
    platform_db.refresh(coupon)
    return coupon


def delete(platform_db: Session, coupon: Coupon) -> None:
    """Delete a coupon nobody has used. Used coupons are turned off instead, to keep the history.

    Raises:
        VhealthError(409, "coupon_in_use").
    """
    used = redemption_count(platform_db, coupon)
    if used:
        raise VhealthError(409, "coupon_in_use", f"{coupon.code} was redeemed {used} time{'s' if used != 1 else ''}. Make it inactive instead.")
    coupon.current_version_id = None
    platform_db.flush()
    platform_db.query(CouponVersion).filter(CouponVersion.coupon_id == coupon.id).delete()
    platform_db.delete(coupon)
    platform_db.commit()


def has_bought(platform_db: Session, owner_type: str, owner_id: int) -> bool:
    """Whether the billed account (an organization, or a person for personal plans) has ever bought a plan.

    "Bought" means an order that is paid (including ₹0 orders from a 100% coupon) or waiting for
    payment approval. Free trials don't count, so a trial converting to paid is still a new customer.
    """
    from app.models.billing import Order
    return platform_db.query(Order.id).filter(
        Order.owner_type == owner_type, Order.owner_id == owner_id, Order.status.in_(("paid", "awaiting_approval")),
    ).first() is not None


def customer_uses(platform_db: Session, coupon_id: int, owner_type: str, owner_id: int) -> int:
    """How many uses of a coupon the billed account holds (an organization's, whoever in it paid).

    Uses held by unpaid orders count too; they come back if the order is rejected or canceled.
    """
    ids = _version_ids(platform_db, coupon_id)
    if not ids:
        return 0
    used = platform_db.query(CouponRedemption).filter(CouponRedemption.coupon_version_id.in_(ids))
    if owner_type == "organization":
        return used.filter(CouponRedemption.org_id == owner_id).count()
    return used.filter(CouponRedemption.org_id.is_(None), CouponRedemption.user_id == owner_id).count()


def _per_customer_error(cv: CouponVersion, owner_type: str) -> VhealthError:
    """The refusal for an organization (or person) that has used up its uses of a coupon."""
    who = "This organization has" if owner_type == "organization" else "You've"
    if cv.max_per_customer == 1:
        return _err("coupon_already_used", f"{who} already used that coupon")
    return _err("coupon_already_used", f"{who} used that coupon the maximum {cv.max_per_customer} times")


def find_valid(platform_db: Session, code: str, owner_type: str, owner_id: int, user: User,
               currency: str) -> tuple[Coupon, CouponVersion]:
    """The coupon behind a code a customer typed, if they may use it now for an order in ``currency``.

    Checks, in order (each a 422 with a plain message): unknown or off (``coupon_invalid``), past its
    last day (``coupon_expired``), other currency (``coupon_not_for_currency``), not one of the picked
    people (``coupon_not_for_you``), new customers only (``coupon_new_customers_only``), total uses gone
    (``coupon_used_up``), this organization's uses gone (``coupon_already_used``). The plan is checked by
    :func:`check_plan`; :func:`redeem` re-checks the limits under a lock.
    """
    coupon = platform_db.query(Coupon).filter(Coupon.code == (code or "").strip().upper()).first()
    cv = current_version(platform_db, coupon) if coupon else None
    if coupon is None or cv is None or coupon.status != "active":
        raise _err("coupon_invalid", "That coupon code isn't valid")
    if cv.expires_at and cv.expires_at.replace(tzinfo=cv.expires_at.tzinfo or timezone.utc) <= datetime.now(timezone.utc):
        raise _err("coupon_expired", "That coupon has expired")
    if cv.currency != currency:
        raise _err("coupon_not_for_currency", f"That coupon is for prices in {(cv.currency or '').upper()}")
    if cv.allowed_user_ids_json and user.id not in cv.allowed_user_ids_json:
        raise _err("coupon_not_for_you", f"That coupon isn't available to {user.email}")
    if cv.new_customers_only and has_bought(platform_db, owner_type, owner_id):
        raise _err("coupon_new_customers_only", "That coupon is only for an organization's first purchase")
    if cv.max_redemptions is not None and (cv.redemptions_count or 0) >= cv.max_redemptions:
        raise _err("coupon_used_up", "That coupon has been used up")
    if customer_uses(platform_db, coupon.id, owner_type, owner_id) >= cv.max_per_customer:
        raise _per_customer_error(cv, owner_type)
    return coupon, cv


def check_plan(platform_db: Session, cv: CouponVersion, plan: Plan) -> None:
    """Refuse (422 ``coupon_not_for_plan``) when the coupon is limited to other plans."""
    if cv.applies_to_plan_ids_json and plan.id not in cv.applies_to_plan_ids_json:
        raise _err("coupon_not_for_plan", f"That coupon doesn't apply to {plan.name}")


def discounted(amount: int, cv: CouponVersion) -> int:
    """The price after the coupon, in minor units (never below 0).

    Percent rounds half up, like the console preview, and is limited by ``max_discount`` when set:
    10% of ₹1,000 with a ₹50 cap is ₹950, not ₹900.
    """
    if cv.discount_type == "percent":
        after = (amount * (100 - cv.percent_off) * 2 + 100) // 200
        if cv.max_discount is not None and amount - after > cv.max_discount:
            after = amount - cv.max_discount
        return after
    return max(0, amount - (cv.amount_off or 0))


def redeem(platform_db: Session, cv: CouponVersion, owner_type: str, owner_id: int, user: User,
           subscription_id: int | None, price: PlanPrice, amount_after: int) -> CouponRedemption:
    """Take one use of the coupon for an order, safe against simultaneous checkouts.

    Flushes but doesn't commit. On refusal the session is rolled back, so call it before writing
    anything else in the request.

    Raises:
        VhealthError(422, "coupon_used_up" | "coupon_already_used").
    """
    # One conditional UPDATE takes the coupon row's lock until this transaction ends: a second checkout
    # for the same coupon waits here, then re-checks both limits (total, this organization's) against
    # the first one's committed use.
    taken = platform_db.execute(
        sql_update(CouponVersion)
        .where(CouponVersion.id == cv.id,
               CouponVersion.max_redemptions.is_(None) | (CouponVersion.redemptions_count < CouponVersion.max_redemptions))
        .values(redemptions_count=CouponVersion.redemptions_count + 1)
    ).rowcount
    if not taken:
        platform_db.rollback()
        raise _err("coupon_used_up", "That coupon has been used up")
    if customer_uses(platform_db, cv.coupon_id, owner_type, owner_id) >= cv.max_per_customer:
        platform_db.rollback()
        raise _per_customer_error(cv, owner_type)
    red = CouponRedemption(
        coupon_version_id=cv.id,
        org_id=owner_id if owner_type == "organization" else None,
        user_id=user.id,
        subscription_id=subscription_id,
        discount_snapshot_json={
            "discount_type": cv.discount_type, "percent_off": cv.percent_off, "amount_off": cv.amount_off,
            "max_discount": cv.max_discount, "currency": price.currency, "interval": price.interval,
            "list_amount": price.unit_amount, "amount_after": amount_after,
        },
        status="active",
    )
    platform_db.add(red)
    platform_db.flush()
    return red


def release(platform_db: Session, redemption_id: int | None) -> None:
    """Give a use back (payment rejected or order abandoned) so the customer can use it again. Flushes."""
    red = platform_db.query(CouponRedemption).filter(CouponRedemption.id == redemption_id).first() if redemption_id else None
    if red is None:
        return
    platform_db.execute(
        sql_update(CouponVersion)
        .where(CouponVersion.id == red.coupon_version_id, CouponVersion.redemptions_count > 0)
        .values(redemptions_count=CouponVersion.redemptions_count - 1)
    )
    platform_db.delete(red)
    platform_db.flush()


def terms_out(platform_db: Session, coupon: Coupon, cv: CouponVersion) -> dict[str, Any]:
    """What a customer sees about a coupon they applied (also frozen into each order's snapshot)."""
    plan_codes = None
    if cv.applies_to_plan_ids_json:
        plan_codes = [p.code for p in platform_db.query(Plan).filter(Plan.id.in_(cv.applies_to_plan_ids_json))]
    return {
        "code": coupon.code, "name": coupon.name, "discount_type": cv.discount_type,
        "percent_off": cv.percent_off, "amount_off": cv.amount_off, "max_discount": cv.max_discount,
        "currency": cv.currency, "plan_codes": plan_codes,
        "expires_at": cv.expires_at.isoformat() if cv.expires_at else None,
    }


def coupon_out(platform_db: Session, coupon: Coupon, *, with_redemptions: bool = False) -> dict[str, Any]:
    """A coupon for the admin site: settings, picked people (id and email), use count and optionally the uses."""
    cv = current_version(platform_db, coupon)
    out: dict[str, Any] = {"id": coupon.id, "code": coupon.code, "name": coupon.name, "status": coupon.status,
                           "redemptions": redemption_count(platform_db, coupon)}
    if cv:
        people = platform_db.query(User.id, User.email).filter(User.id.in_(cv.allowed_user_ids_json or [])).all()
        out.update({
            "discount_type": cv.discount_type, "percent_off": cv.percent_off, "amount_off": cv.amount_off,
            "max_discount": cv.max_discount, "currency": cv.currency,
            "applies_to_plan_ids": cv.applies_to_plan_ids_json or [], "max_redemptions": cv.max_redemptions,
            "max_per_customer": cv.max_per_customer, "new_customers_only": cv.new_customers_only,
            "expires_at": cv.expires_at.isoformat() if cv.expires_at else None,
            "allowed_users": [{"id": uid, "email": email} for uid, email in sorted(people, key=lambda p: p[1])],
        })
    if with_redemptions:
        ids = _version_ids(platform_db, coupon.id)
        rows = platform_db.query(CouponRedemption).filter(CouponRedemption.coupon_version_id.in_(ids)).order_by(
            CouponRedemption.redeemed_at.desc()).limit(200).all() if ids else []
        emails = {u.id: u.email for u in platform_db.query(User).filter(User.id.in_([r.user_id for r in rows if r.user_id]))}
        out["redemption_list"] = [{
            "id": r.id, "org_id": r.org_id, "user_email": emails.get(r.user_id), "subscription_id": r.subscription_id,
            "redeemed_at": r.redeemed_at.isoformat() if r.redeemed_at else None, **(r.discount_snapshot_json or {}),
        } for r in rows]
    return out
