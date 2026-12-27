"""Coupons: admin CRUD, the checks a typed code must pass, uses per customer, and checkout."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from tests.conftest import fill_billing_details
from tests.test_billing import _signup_and_login

UPI = {"vpa": "pay@okaxis", "payee_name": "Example Studio"}


@pytest.fixture
def admin(client, admin_token):
    """Admin headers, with UPI set up so paid orders can be created."""
    h = {"Authorization": f"Bearer {admin_token}"}
    client.put("/api/v1/platform/billing/payment-methods/upi", headers=h, json={"values": UPI})
    return h


def _plan(db_session, code, *, inr=249900, usd=2900, trial_days=0):
    """An active developer plan with INR and USD monthly prices; returns its id."""
    from app.models.pricing import Plan, PlanPrice, PlanVersion
    plan = Plan(code=code, name=code.split("_")[0].title(), audience="developer", status="active")
    db_session.add(plan)
    db_session.flush()
    pv = PlanVersion(plan_id=plan.id, version=1, limits_json={}, features_json={}, trial_days=trial_days)
    db_session.add(pv)
    db_session.flush()
    db_session.add(PlanPrice(plan_version_id=pv.id, provider="manual", currency="inr", interval="month", unit_amount=inr))
    db_session.add(PlanPrice(plan_version_id=pv.id, provider="manual", currency="usd", interval="month", unit_amount=usd))
    plan.current_version_id = pv.id
    db_session.commit()
    return plan.id


def _coupon(client, admin, **settings):
    """Create a coupon (default: FREE, 100% off, INR) and return it."""
    body = {"code": "FREE", "name": "Free month", "discount_type": "percent", "percent_off": 100, "currency": "inr", **settings}
    resp = client.post("/api/v1/platform/coupons", json=body, headers=admin)
    assert resp.status_code == 200, resp.text
    return resp.json()


def _user_id(db_session, email):
    from app.models.platform import User
    return db_session.query(User).filter(User.email == email).one().id


def _signup(client, email):
    """A signed-up person; returns their auth headers."""
    return {"Authorization": f"Bearer {_signup_and_login(client, email)}"}


def _new_org(client, h, name="Org", country="IN"):
    org_id = client.post("/api/v1/developer/organizations", json={"name": name, "billing_country": country}, headers=h).json()["id"]
    fill_billing_details(client, org_id, h, country)
    return org_id


def _org(client, email, country="IN"):
    """A new person with a new organization; returns (org_id, headers)."""
    h = _signup(client, email)
    return _new_org(client, h, f"Org {email}", country), h


def _checkout(client, org_id, h, plan_code, coupon=None):
    return client.post(f"/api/v1/developer/organizations/{org_id}/billing/checkout", headers=h,
                       json={"org_id": org_id, "plan_code": plan_code, "interval": "month", "coupon_code": coupon})


def _lookup(client, org_id, h, code):
    """The coupon check the console runs on "Apply"; returns the JSON (terms, or an error envelope)."""
    return client.post(f"/api/v1/developer/organizations/{org_id}/billing/coupon", json={"code": code}, headers=h).json()


def _err(resp):
    return resp.json().get("error", {}).get("code")


def _approve_paid(client, db_session, admin, org_id, h, order_id):
    """Report a UPI payment for an order and approve it."""
    from app.models.billing import Order
    order = db_session.query(Order).filter(Order.id == order_id).one()
    client.post(f"/api/v1/developer/organizations/{org_id}/billing/orders/{order_id}/paid", headers=h, data={
        "method": "upi", "transaction_id": f"UTR{order_id:06d}", "amount": f"{order.amount / 100:.2f}",
        "paid_at": "2026-12-01T10:00"})
    resp = client.post(f"/api/v1/platform/billing/orders/{order_id}/approve", headers=admin, json={})
    assert resp.status_code == 200, resp.text


def test_free_coupon_for_a_picked_account(client, db_session, admin):
    plan_id = _plan(db_session, "scale_c")
    _plan(db_session, "other_c")
    org_id, h = _org(client, "chosen@example.com")
    _org(client, "someone@example.com")
    coupon = _coupon(client, admin, applies_to_plan_ids=[plan_id], allowed_user_ids=[_user_id(db_session, "chosen@example.com")])
    assert coupon["allowed_users"] == [{"id": _user_id(db_session, "chosen@example.com"), "email": "chosen@example.com"}]

    terms = _lookup(client, org_id, h, "free")
    assert terms["percent_off"] == 100 and terms["plan_codes"] == ["scale_c"] and terms["uses_left"] == 1
    assert _err(_checkout(client, org_id, h, "other_c", "FREE")) == "coupon_not_for_plan"

    resp = _checkout(client, org_id, h, "scale_c", "FREE")
    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "active" and resp.json()["coupon"] == "FREE"  # ₹0: paid at once
    from app.models.billing import Subscription
    sub = db_session.query(Subscription).filter(Subscription.id == resp.json()["subscription_id"]).one()
    assert (sub.current_period_end - sub.current_period_start).days == 30  # one use = one billing period
    read_back = client.get(f"/api/v1/developer/organizations/{org_id}/billing/subscription", headers=h).json()
    assert read_back["coupon"] == {"code": "FREE", "amount_after": 0}

    detail = client.get(f"/api/v1/platform/coupons/{coupon['id']}", headers=admin).json()
    assert detail["redemptions"] == 1 and detail["redemption_list"][0]["user_email"] == "chosen@example.com"
    assert client.delete(f"/api/v1/platform/coupons/{coupon['id']}", headers=admin).status_code == 409


def test_refusals(client, db_session, admin):
    _plan(db_session, "launch_c")
    org_id, h = _org(client, "someone@example.com")
    _org(client, "vip@example.com")
    assert _err_of(_lookup(client, org_id, h, "NOPE")) == "coupon_invalid"
    _coupon(client, admin, code="VIP", allowed_user_ids=[_user_id(db_session, "vip@example.com")])
    assert _err_of(_lookup(client, org_id, h, "VIP")) == "coupon_not_for_you"
    _coupon(client, admin, code="OLD", expires_at=(datetime.now(timezone.utc) - timedelta(days=1)).isoformat())
    assert _err_of(_lookup(client, org_id, h, "OLD")) == "coupon_expired"
    paused = _coupon(client, admin, code="PAUSED")
    client.patch(f"/api/v1/platform/coupons/{paused['id']}", json={"status": "inactive"}, headers=admin)
    assert _err_of(_lookup(client, org_id, h, "PAUSED")) == "coupon_invalid"
    _coupon(client, admin, code="USD5", discount_type="amount", percent_off=None, amount_off=500, currency="usd")
    assert _err_of(_lookup(client, org_id, h, "USD5")) == "coupon_not_for_currency"  # INR organization
    assert _err(_checkout(client, org_id, h, "launch_c", "USD5")) == "coupon_not_for_currency"

    _coupon(client, admin, code="ONEUSE", max_redemptions=1)
    assert _checkout(client, org_id, h, "launch_c", "ONEUSE").status_code == 200
    other_org, other_h = _org(client, "other@example.com")
    assert _err_of(_lookup(client, other_org, other_h, "ONEUSE")) == "coupon_used_up"
    assert client.delete(f"/api/v1/platform/coupons/{paused['id']}", headers=admin).status_code == 204


def _err_of(body):
    return body.get("error", {}).get("code")


def test_percent_cap_and_fixed_amount(client, db_session, admin):
    _plan(db_session, "cap_c", inr=100000)
    _coupon(client, admin, code="TEN50", percent_off=10, max_discount=5000)  # 10% up to ₹50
    _coupon(client, admin, code="FLAT", discount_type="amount", percent_off=None, amount_off=30000)
    org_id, h = _org(client, "cap@example.com")
    from app.models.billing import Order
    order = db_session.query(Order).filter(Order.id == _checkout(client, org_id, h, "cap_c", "TEN50").json()["order_id"]).one()
    assert order.amount == 95000 and order.snapshot_json["coupon"]["max_discount"] == 5000  # 10% = ₹100, capped at ₹50
    order2 = db_session.query(Order).filter(Order.id == _checkout(client, org_id, h, "cap_c", "FLAT").json()["order_id"]).one()
    assert order2.amount == 70000


def test_uses_are_counted_per_organization(client, db_session, admin):
    """Default 1 use; raising it to N lets an organization use it N times, one order each.

    Each organization is billed separately, so each has its own allowance (Stripe/Recurly: per customer
    account); who in the organization pays doesn't matter.
    """
    _plan(db_session, "per_c", inr=10000)
    _coupon(client, admin, code="ONCE", percent_off=10)
    _coupon(client, admin, code="TWICE", percent_off=10, max_per_customer=2)
    org_a, h = _org(client, "owner@example.com")

    first = _checkout(client, org_a, h, "per_c", "ONCE").json()["order_id"]
    _approve_paid(client, db_session, admin, org_a, h, first)
    from app.models.billing import Subscription
    db_session.query(Subscription).update({"status": "canceled"})  # period over; buying again
    db_session.commit()

    assert _err(_checkout(client, org_a, h, "per_c", "ONCE")) == "coupon_already_used"  # same organization
    from app.models.organization import OrganizationMember
    h2 = _signup(client, "colleague@example.com")
    db_session.add(OrganizationMember(org_id=org_a, user_id=_user_id(db_session, "colleague@example.com"), role="admin", status="active"))
    db_session.commit()
    refused = _checkout(client, org_a, h2, "per_c", "ONCE")  # someone else paying for the same organization
    assert _err(refused) == "coupon_already_used" and "This organization has already used" in refused.json()["error"]["message"]
    org_b = _new_org(client, h, "Second org")  # a separate organization, billed separately
    assert _checkout(client, org_b, h, "per_c", "ONCE").json()["status"] == "pending"

    assert _lookup(client, org_a, h, "TWICE")["uses_left"] == 2
    o1 = _checkout(client, org_a, h, "per_c", "TWICE").json()["order_id"]
    _approve_paid(client, db_session, admin, org_a, h, o1)
    db_session.query(Subscription).update({"status": "canceled"})
    db_session.commit()
    assert _lookup(client, org_a, h, "TWICE")["uses_left"] == 1
    o2 = _checkout(client, org_a, h2, "per_c", "TWICE").json()["order_id"]  # second use, by the colleague
    _approve_paid(client, db_session, admin, org_a, h2, o2)
    db_session.query(Subscription).update({"status": "canceled"})
    db_session.commit()
    resp = _checkout(client, org_a, h, "per_c", "TWICE")
    assert _err(resp) == "coupon_already_used" and "maximum 2 times" in resp.json()["error"]["message"]


def test_new_customers_only(client, db_session, admin):
    """An organization is new until it has bought; a trial isn't a purchase."""
    _plan(db_session, "new_c", inr=10000)
    _plan(db_session, "trial_c", inr=10000, trial_days=14)
    _coupon(client, admin, code="WELCOME", percent_off=20, new_customers_only=True)
    _coupon(client, admin, code="OTHER", percent_off=5)

    org_t, ht = _org(client, "trial@example.com")
    assert _checkout(client, org_t, ht, "trial_c").json()["status"] == "trialing"
    assert _lookup(client, org_t, ht, "WELCOME")["percent_off"] == 20  # converting a trial is a first purchase

    org_a, h = _org(client, "buyer@example.com")
    order = _checkout(client, org_a, h, "new_c", "OTHER").json()["order_id"]
    _approve_paid(client, db_session, admin, org_a, h, order)
    assert _err_of(_lookup(client, org_a, h, "WELCOME")) == "coupon_new_customers_only"
    from app.models.organization import OrganizationMember
    h2 = _signup(client, "colleague@example.com")
    db_session.add(OrganizationMember(org_id=org_a, user_id=_user_id(db_session, "colleague@example.com"), role="admin", status="active"))
    db_session.commit()
    assert _err_of(_lookup(client, org_a, h2, "WELCOME")) == "coupon_new_customers_only"  # same org, other person
    org_b = _new_org(client, h, "Another")
    assert _lookup(client, org_b, h, "WELCOME")["percent_off"] == 20  # a new organization hasn't bought


def test_settings_validation(client, admin):
    bad = [
        {"discount_type": "percent", "percent_off": 10},  # no currency
        {"discount_type": "percent", "percent_off": 0, "currency": "inr"},
        {"discount_type": "percent", "percent_off": 101, "currency": "inr"},
        {"discount_type": "percent", "percent_off": 10, "max_discount": 0, "currency": "inr"},
        {"discount_type": "amount", "amount_off": 0, "currency": "inr"},
        {"discount_type": "percent", "percent_off": 10, "currency": "eur"},
        {"discount_type": "percent", "percent_off": 10, "currency": "inr", "applies_to_plan_ids": [99999]},
        {"discount_type": "percent", "percent_off": 10, "currency": "inr", "max_redemptions": 0},
        {"discount_type": "percent", "percent_off": 10, "currency": "inr", "max_per_customer": 0},
        {"discount_type": "percent", "percent_off": 10, "currency": "inr", "allowed_user_ids": [99999]},
    ]
    for i, settings in enumerate(bad):
        resp = client.post("/api/v1/platform/coupons", json={"code": f"BAD{i}", "name": "x", **settings}, headers=admin)
        assert resp.status_code == 422, (settings, resp.text)
    assert client.post("/api/v1/platform/coupons", json={"code": "has space", "name": "x", "discount_type": "percent",
                                                         "percent_off": 10, "currency": "inr"}, headers=admin).status_code == 422


def test_discount_rounding_and_cap():
    from app.models.pricing import CouponVersion
    from app.services.coupon_service import discounted
    assert discounted(249900, CouponVersion(discount_type="percent", percent_off=15)) == 212415
    assert discounted(999, CouponVersion(discount_type="percent", percent_off=50)) == 500  # 499.5 rounds up
    assert discounted(100000, CouponVersion(discount_type="percent", percent_off=10, max_discount=5000)) == 95000
    assert discounted(30000, CouponVersion(discount_type="percent", percent_off=10, max_discount=5000)) == 27000  # under the cap
    assert discounted(500, CouponVersion(discount_type="amount", amount_off=800)) == 0


def test_last_use_cant_be_taken_twice(client, db_session, admin):
    """Two checkouts that both passed the early check: only one gets the last use."""
    from app.core.errors import VhealthError
    from app.models.platform import User
    from app.models.pricing import CouponVersion, PlanPrice
    from app.services import coupon_service
    _plan(db_session, "race_c")
    coupon = _coupon(client, admin, code="LAST1", max_redemptions=1)
    _signup(client, "first@example.com")
    _signup(client, "second@example.com")
    cv = db_session.query(CouponVersion).filter(CouponVersion.coupon_id == coupon["id"]).one()
    price = db_session.query(PlanPrice).first()
    first = db_session.query(User).filter(User.email == "first@example.com").one()
    second = db_session.query(User).filter(User.email == "second@example.com").one()
    coupon_service.redeem(db_session, cv, "user", first.id, first, None, price, 0)
    db_session.commit()
    with pytest.raises(VhealthError) as err:
        coupon_service.redeem(db_session, cv, "user", second.id, second, None, price, 0)
    assert err.value.code == "coupon_used_up"
    db_session.refresh(cv)
    assert cv.redemptions_count == 1


def test_same_customer_cant_exceed_their_uses_at_once(client, db_session, admin):
    """Both checkouts passed find_valid; redeem re-checks the account's count under the lock."""
    from app.core.errors import VhealthError
    from app.models.platform import User
    from app.models.pricing import CouponRedemption, CouponVersion, PlanPrice
    from app.services import coupon_service
    _plan(db_session, "twice_c")
    coupon = _coupon(client, admin, code="ONCE2")
    _signup(client, "twice@example.com")
    cv = db_session.query(CouponVersion).filter(CouponVersion.coupon_id == coupon["id"]).one()
    price = db_session.query(PlanPrice).first()
    user = db_session.query(User).filter(User.email == "twice@example.com").one()
    red = coupon_service.redeem(db_session, cv, "user", user.id, user, None, price, 0)
    db_session.commit()
    with pytest.raises(VhealthError) as err:
        coupon_service.redeem(db_session, cv, "user", user.id, user, None, price, 0)
    assert err.value.code == "coupon_already_used"
    db_session.refresh(cv)
    assert cv.redemptions_count == 1  # the refused attempt's increment was rolled back
    coupon_service.release(db_session, red.id)  # e.g. payment rejected: the use comes back
    db_session.commit()
    db_session.refresh(cv)
    assert cv.redemptions_count == 0 and db_session.query(CouponRedemption).count() == 0
    coupon_service.redeem(db_session, cv, "user", user.id, user, None, price, 0)
    db_session.commit()
