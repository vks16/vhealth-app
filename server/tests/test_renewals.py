"""Renewals: renewal orders 3 days before a period ends at the plan's latest price, renewing
from Billing with a coupon, the drop to Free when unpaid, and subscriptions an admin adds."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.core.security import ensure_utc
from app.models.billing import Order, Subscription
from app.models.pricing import Plan, PlanPrice, PlanVersion
from app.models.system import AuditLog, EmailLog
from app.services import entitlements_service, renewal_service
from tests.test_orders import _checkout, _coupon, _org, _paid, _plan, admin  # noqa: F401 (admin is a fixture)


def _active(client, db_session, admin, email, plan="growth_o"):  # noqa: F811
    """An organization with a paid, approved month of ``plan``."""
    org_id, h = _org(client, email)
    order_id = _checkout(client, org_id, h, plan=plan).json()["order_id"]
    _paid(client, org_id, h, order_id, amount="2499")
    approved = client.post(f"/api/v1/platform/billing/orders/{order_id}/approve", headers=admin, json={})
    assert approved.status_code == 200, approved.text
    db_session.expire_all()
    sub = db_session.query(Subscription).filter(Subscription.owner_id == org_id, Subscription.status == "active").one()
    return org_id, h, sub


def _new_version(db_session, plan_code, inr):
    """Publish version 2 of a plan with a new INR monthly price."""
    plan = db_session.query(Plan).filter(Plan.code == plan_code).one()
    pv = PlanVersion(plan_id=plan.id, version=2, limits_json={"apps": 9}, features_json={}, trial_days=0)
    db_session.add(pv)
    db_session.flush()
    db_session.add(PlanPrice(plan_version_id=pv.id, provider="manual", currency="inr", interval="month", unit_amount=inr))
    plan.current_version_id = pv.id
    db_session.commit()
    return pv.id


def _ends_in(db_session, sub, delta):
    sub.current_period_end = datetime.now(timezone.utc) + delta
    db_session.commit()
    return ensure_utc(sub.current_period_end)


def test_renewal_order_uses_the_latest_price_and_extends_from_the_old_end(client, db_session, admin):  # noqa: F811
    _plan(db_session)
    org_id, h, sub = _active(client, db_session, admin, "renew@example.com")
    assert renewal_service.create_renewals(db_session) == 0  # 30 days left: too early
    v2 = _new_version(db_session, "growth_o", 299900)
    old_end = _ends_in(db_session, sub, timedelta(days=2))

    assert renewal_service.create_renewals(db_session) == 1
    assert renewal_service.create_renewals(db_session) == 0  # one per period
    order = db_session.query(Order).filter(Order.renews_subscription_id == sub.id).one()
    assert (order.status, order.amount, order.coupon_redemption_id, order.plan_version_id) == ("pending", 299900, None, v2)
    assert order.snapshot_json["renewal"]["subscription_id"] == sub.id
    mail = db_session.query(EmailLog).filter(EmailLog.template == "renewal_due").one()
    assert mail.to_email == "renew@example.com" and f"/billing/orders/{order.id}" in mail.body_text
    assert "₹2,999.00 (GST included)" in mail.body_text and "Have a coupon?" in mail.body_text

    seen = client.get(f"/api/v1/developer/organizations/{org_id}/billing/orders/{order.id}", headers=h).json()
    assert seen["renews_subscription_id"] == sub.id and seen["pay"]["methods"]
    sent = _paid(client, org_id, h, order.id, amount="2999").json()
    ticket = client.get(f"/api/v1/platform/support/tickets/{sent['ticket_id']}", headers=admin).json()
    assert f"Renewal of subscription #{sub.id}: adds one month from {old_end:%Y-%m-%d}" in ticket["messages"][0]["body_text"]
    client.post(f"/api/v1/platform/billing/orders/{order.id}/approve", headers=admin, json={})
    db_session.expire_all()
    assert db_session.query(Subscription).filter(Subscription.owner_id == org_id).count() == 1
    db_session.refresh(sub)
    assert ensure_utc(sub.current_period_end) == old_end + timedelta(days=30)
    assert (sub.status, sub.plan_version_id, sub.unit_amount) == ("active", v2, 299900)
    assert entitlements_service.resolve_entitlements(db_session, "organization", org_id).limits["apps"] == 9


def test_renew_from_billing_with_a_coupon_replaces_the_renewal_order(client, db_session, admin):  # noqa: F811
    _plan(db_session)
    _plan(db_session, "other_o")
    org_id, h, sub = _active(client, db_session, admin, "coupon-renew@example.com")
    sub_view = client.get(f"/api/v1/developer/organizations/{org_id}/billing/subscription", headers=h).json()
    assert sub_view["renew_prices"] == {"month": 249900}
    _ends_in(db_session, sub, timedelta(days=1))
    renewal_service.create_renewals(db_session)
    auto = db_session.query(Order).filter(Order.renews_subscription_id == sub.id).one()

    assert _checkout(client, org_id, h, plan="other_o").json()["error"]["code"] == "already_subscribed"
    _coupon(client, admin)
    resp = _checkout(client, org_id, h, coupon="SAVE15")
    assert resp.status_code == 200, resp.text
    assert resp.json()["renewal"] is True and resp.json()["coupon"] == "SAVE15"
    db_session.expire_all()
    assert db_session.get(Order, auto.id).status == "canceled"
    mine = db_session.get(Order, resp.json()["order_id"])
    assert (mine.renews_subscription_id, mine.amount) == (sub.id, 212415)


def test_new_customer_coupons_do_not_apply_to_renewals(client, db_session, admin):  # noqa: F811
    _plan(db_session)
    org_id, h, _ = _active(client, db_session, admin, "returning@example.com")
    _coupon(client, admin, code="WELCOME", new_customers_only=True)
    assert _checkout(client, org_id, h, coupon="WELCOME").status_code == 422


def test_unpaid_period_end_drops_to_free_unless_a_payment_is_being_checked(client, db_session, admin):  # noqa: F811
    _plan(db_session)
    lapsing_id, _, lapsing = _active(client, db_session, admin, "lapse@example.com")
    held_id, held_h, held = _active(client, db_session, admin, "held@example.com")
    _ends_in(db_session, lapsing, timedelta(days=2))
    _ends_in(db_session, held, timedelta(days=2))
    renewal_service.create_renewals(db_session)
    order = db_session.query(Order).filter(Order.renews_subscription_id == held.id).one()
    _paid(client, held_id, held_h, order.id, amount="2499")

    _ends_in(db_session, lapsing, timedelta(seconds=-1))
    held_end = _ends_in(db_session, held, timedelta(seconds=-1))
    assert renewal_service.end_lapsed(db_session) == 1
    db_session.expire_all()
    assert db_session.get(Subscription, lapsing.id).status == "canceled"
    assert entitlements_service.resolve_entitlements(db_session, "organization", lapsing_id).plan_code == "dev_free"
    ended = db_session.query(EmailLog).filter(EmailLog.template == "plan_ended").one()
    assert ended.to_email == "lapse@example.com" and "Free plan" in ended.body_text
    assert db_session.get(Subscription, held.id).status == "active"  # waits for the admin

    client.post(f"/api/v1/platform/billing/orders/{order.id}/approve", headers=admin, json={})
    db_session.expire_all()
    renewed = db_session.get(Subscription, held.id)
    assert renewed.status == "active"
    assert ensure_utc(renewed.current_period_end) == held_end + timedelta(days=30)  # from the old end, not the approval


def test_admin_adds_a_subscription_then_extends_it(client, db_session, admin):  # noqa: F811
    _plan(db_session)
    org_id, h = _org(client, "granted@example.com")
    url = "/api/v1/platform/billing/subscriptions"
    resp = client.post(url, headers=admin, json={"org_id": org_id, "plan_code": "growth_o", "interval": "month",
                                                  "amount_received": 0, "note": "Launch partner"})
    assert resp.status_code == 201, resp.text
    sub = resp.json()["subscription"]
    assert (sub["status"], sub["plan_code"], sub["owner_name"]) == ("active", "growth_o", "Org granted@example.com")

    [order] = client.get(f"/api/v1/developer/organizations/{org_id}/billing/orders", headers=h).json()
    assert (order["status"], order["method_label"], order["amount"], order["decision_note"]) == \
        ("paid", "added by an admin", 0, "Launch partner")
    assert db_session.query(AuditLog).filter(AuditLog.action == "subscription_granted").count() == 1
    assert db_session.query(EmailLog).filter(EmailLog.template == "subscription_granted").one().to_email == "granted@example.com"

    again = client.post(url, headers=admin, json={"org_id": org_id, "plan_code": "growth_o", "interval": "month",
                                                   "amount_received": 249900}).json()["subscription"]
    assert again["id"] == sub["id"]
    first_end = datetime.fromisoformat(sub["current_period_end"])
    assert datetime.fromisoformat(again["current_period_end"]) - first_end == timedelta(days=30)
    listed = client.get(f"{url}?owner_id={org_id}&owner_type=organization", headers=admin).json()
    assert listed["total"] == 1 and listed["items"][0]["plan_name"] == "Growth"
    assert client.post(url, headers=admin, json={"org_id": 99999, "plan_code": "growth_o", "interval": "month"}).status_code == 404
    assert client.post(url, headers=h, json={"org_id": org_id, "plan_code": "growth_o", "interval": "month"}).status_code == 403
