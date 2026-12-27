"""Orders and payments: any coupon works with every method; manual payments go through
"I have paid" -> billing ticket with the order -> admin approve (active) or reject (emailed, payment_failed)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from app.core.config import get_settings
from app.models.billing import Order, Subscription
from app.models.pricing import CouponVersion
from app.models.support import SupportTicket, SupportTicketAttachment, SupportTicketMessage
from app.models.system import EmailLog
from tests.conftest import fill_billing_details
from tests.test_billing import _signup_and_login

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64


@pytest.fixture
def admin(client, admin_token, monkeypatch):
    monkeypatch.setenv("PLATFORM_ADMIN_EMAILS", "owner@example.com, finance@example.com")
    get_settings.cache_clear()
    h = {"Authorization": f"Bearer {admin_token}"}
    for key, values in (("upi", {"vpa": "yourname@okhdfcbank", "payee_name": "Example Studio"}),
                        ("paypal", {"link": "https://paypal.me/example"})):
        resp = client.put(f"/api/v1/platform/billing/payment-methods/{key}", headers=h, json={"values": values})
        assert resp.status_code == 200, resp.text
    yield h
    get_settings.cache_clear()


def _plan(db_session, code="growth_o", *, inr=249900, usd=2900, trial_days=0):
    from app.models.pricing import Plan, PlanPrice, PlanVersion
    plan = Plan(code=code, name=code.split("_")[0].title(), audience="developer", status="active")
    db_session.add(plan)
    db_session.flush()
    pv = PlanVersion(plan_id=plan.id, version=1, limits_json={"apps": 5}, features_json={}, trial_days=trial_days)
    db_session.add(pv)
    db_session.flush()
    db_session.add(PlanPrice(plan_version_id=pv.id, provider="manual", currency="inr", interval="month", unit_amount=inr))
    db_session.add(PlanPrice(plan_version_id=pv.id, provider="manual", currency="usd", interval="month", unit_amount=usd))
    plan.current_version_id = pv.id
    db_session.commit()
    return plan.id


def _org(client, email, country="IN"):
    h = {"Authorization": f"Bearer {_signup_and_login(client, email)}"}
    org_id = client.post("/api/v1/developer/organizations", json={"name": f"Org {email}", "billing_country": country},
                         headers=h).json()["id"]
    fill_billing_details(client, org_id, h, country)
    return org_id, h


def _checkout(client, org_id, h, plan="growth_o", coupon=None):
    return client.post(f"/api/v1/developer/organizations/{org_id}/billing/checkout", headers=h, json={
        "org_id": org_id, "plan_code": plan, "interval": "month", "coupon_code": coupon})


def _coupon(client, admin, **settings):
    body = {"code": "SAVE15", "name": "15% off", "discount_type": "percent", "percent_off": 15, "currency": "inr", **settings}
    resp = client.post("/api/v1/platform/coupons", headers=admin, json=body)
    assert resp.status_code == 200, resp.text
    return resp.json()


def _paid(client, org_id, h, order_id, **form):
    data = {"method": "upi", "transaction_id": "412345678901", "amount": "2124.15", "paid_at": "2026-12-01T14:30",
            "payer_name": "Dev Person", "note": "Paid from HDFC", **form}
    files = form.pop("files", None)
    data.pop("files", None)
    return client.post(f"/api/v1/developer/organizations/{org_id}/billing/orders/{order_id}/paid", headers=h,
                       data=data, files=files)


def test_payment_method_settings_come_from_the_plugins(client, admin_token):
    h = {"Authorization": f"Bearer {admin_token}"}
    url = "/api/v1/platform/billing/payment-methods"
    listed = client.get(url, headers=h).json()
    by_key = {p["key"]: p for p in listed["providers"]}
    assert set(by_key) == {"upi", "paypal", "razorpay"} and listed["proof_uploads"] is False
    assert by_key["upi"]["enabled"] and not by_key["upi"]["ready"] and [f["name"] for f in by_key["upi"]["fields"]] == ["vpa", "payee_name"]
    assert not by_key["razorpay"]["enabled"] and by_key["razorpay"]["fields"] == [] and "RAZORPAY_KEY_ID" in by_key["razorpay"]["env_note"]

    put = lambda key, values: client.put(f"{url}/{key}", headers=h, json={"values": values})  # noqa: E731
    assert put("upi", {"vpa": "not a vpa", "payee_name": "X"}).status_code == 422
    assert put("upi", {"vpa": "a@okaxis", "payee_name": ""}).status_code == 422
    assert put("paypal", {"link": "https://evil.example/pay"}).status_code == 422
    assert put("razorpay", {"x": "y"}).status_code == 404 and put("nope", {}).status_code == 404
    put("upi", {"vpa": "a@okaxis", "payee_name": "A"})
    saved = {p["key"]: p for p in put("paypal", {"link": "https://paypal.me/a/"}).json()["providers"]}
    assert saved["upi"]["ready"] and saved["paypal"]["fields"][0]["value"] == "https://paypal.me/a"


def test_upi_order_with_coupon_is_approved(client, db_session, admin):
    _plan(db_session)
    _coupon(client, admin)
    org_id, h = _org(client, "buyer@example.com")

    resp = _checkout(client, org_id, h, coupon="save15")
    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "pending" and resp.json()["coupon"] == "SAVE15"
    order_id = resp.json()["order_id"]
    order = client.get(f"/api/v1/developer/organizations/{org_id}/billing/orders/{order_id}", headers=h).json()
    assert order["amount"] == 212415 and order["list_amount"] == 249900
    snap = order["snapshot"]
    assert snap["coupon"]["code"] == "SAVE15" and snap["discount"] == 37485
    assert snap["gst"] == {"rate_percent": 18, "base": 180013, "gst": 32402}
    assert snap["plan"] == {"code": "growth_o", "name": "Growth", "version": 1} and snap["buyer"]["email"] == "buyer@example.com"
    [upi] = order["pay"]["methods"]
    assert (upi["key"], upi["kind"], upi["reference_label"]) == ("upi", "manual", "UPI reference number (UTR)")
    assert "pa=yourname%40okhdfcbank" in upi["link"]["url"] and "am=2124.15" in upi["link"]["url"]
    assert upi["qr"].startswith("data:image/svg+xml;base64,") and {"label": "UPI ID", "value": "yourname@okhdfcbank"} in upi["copy"]

    assert _paid(client, org_id, h, order_id, method="paypal").json()["error"]["code"] == "invalid_method"  # INR order
    sent = _paid(client, org_id, h, order_id)
    assert sent.status_code == 200, sent.text
    assert sent.json()["status"] == "awaiting_approval" and sent.json()["payment"]["transaction_id"] == "412345678901"
    assert _paid(client, org_id, h, order_id).json()["error"]["code"] == "already_submitted"
    assert _checkout(client, org_id, h).json()["error"]["code"] == "payment_pending"  # can't pay twice

    ticket = db_session.query(SupportTicket).filter(SupportTicket.id == sent.json()["ticket_id"]).one()
    assert ticket.category == "billing" and ticket.org_id == org_id and "order #" in ticket.subject
    body = db_session.query(SupportTicketMessage).filter(SupportTicketMessage.ticket_id == ticket.id).one().body_text
    for line in ("Coupon SAVE15 (15% off): -₹374.85", "To pay: ₹2,124.15 (incl. GST ₹324.02 on ₹1,800.13)",
                 "Transaction ID: 412345678901", "Payer: Dev Person"):
        assert line in body
    notified = {e.to_email for e in db_session.query(EmailLog).filter(EmailLog.template == "payment_submitted")}
    assert notified == {"owner@example.com", "finance@example.com"}

    seen = client.get(f"/api/v1/platform/support/tickets/{ticket.id}", headers=admin).json()
    assert seen["order"]["id"] == order_id and seen["order"]["payment"]["amount"] == 212415
    assert seen["requester_email"] == "buyer@example.com" and seen["org_name"] == "Org buyer@example.com"
    listed = client.get("/api/v1/platform/support/tickets", headers=admin).json()
    assert listed[0]["order_status"] == "awaiting_approval"

    approved = client.post(f"/api/v1/platform/billing/orders/{order_id}/approve", headers=admin, json={"note": "UTR matched"})
    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "paid" and approved.json()["decided_by"] == "admin@test.com"
    sub = db_session.query(Subscription).filter(Subscription.id == approved.json()["subscription_id"]).one()
    assert sub.status == "active" and (sub.current_period_end - sub.current_period_start).days == 30
    db_session.refresh(ticket)
    assert ticket.status == "resolved"
    mail = db_session.query(EmailLog).filter(EmailLog.template == "order_decision").one()
    assert mail.to_email == "buyer@example.com" and "Growth is active until" in mail.body_text
    read_back = client.get(f"/api/v1/developer/organizations/{org_id}/billing/subscription", headers=h).json()
    assert read_back["status"] == "active" and read_back["coupon"]["amount_after"] == 212415
    assert client.post(f"/api/v1/platform/billing/orders/{order_id}/reject", headers=admin,
                       json={"message": "too late"}).json()["error"]["code"] == "order_closed"


def test_reject_emails_the_reason_and_gives_the_coupon_back(client, db_session, admin):
    _plan(db_session)
    coupon = _coupon(client, admin, code="ONLY1", max_redemptions=1)
    org_id, h = _org(client, "rejected@example.com")
    order_id = _checkout(client, org_id, h, coupon="ONLY1").json()["order_id"]
    _paid(client, org_id, h, order_id, transaction_id="WRONG-UTR")
    url = f"/api/v1/platform/billing/orders/{order_id}/reject"
    assert client.post(url, headers=admin, json={"message": ""}).status_code == 422

    resp = client.post(url, headers=admin, json={"message": "No payment with that UTR reached our account."})
    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "payment_failed"
    customer_view = client.get(f"/api/v1/developer/organizations/{org_id}/billing/orders/{order_id}", headers=h).json()
    assert customer_view["decision_note"] == "No payment with that UTR reached our account."
    mail = db_session.query(EmailLog).filter(EmailLog.template == "order_decision").one()
    assert mail.to_email == "rejected@example.com" and "No payment with that UTR" in mail.body_text
    cv = db_session.query(CouponVersion).filter(CouponVersion.coupon_id == coupon["id"]).one()
    db_session.refresh(cv)
    assert cv.redemptions_count == 0
    again = _checkout(client, org_id, h, coupon="ONLY1")  # the same customer can try again with the coupon
    assert again.status_code == 200 and again.json()["status"] == "pending"


def test_screenshot_is_required_and_stored_when_storage_is_configured(client, db_session, admin, monkeypatch):
    from app.services import object_storage
    stored = {}
    monkeypatch.setattr(object_storage, "enabled", lambda: True)
    monkeypatch.setattr(object_storage, "put", lambda key, data, ctype: stored.update({key: (data, ctype)}))
    monkeypatch.setattr(object_storage, "signed_url", lambda key, ctype, expires_seconds=300: f"https://r2.example/{key}?sig")
    _plan(db_session)
    org_id, h = _org(client, "shot@example.com")
    order_id = _checkout(client, org_id, h).json()["order_id"]
    assert client.get(f"/api/v1/developer/organizations/{org_id}/billing/orders/{order_id}", headers=h).json()["pay"]["proof_upload"]

    assert _paid(client, org_id, h, order_id, amount="2499").json()["error"]["code"] == "screenshot_required"
    bad = _paid(client, org_id, h, order_id, amount="2499", files={"screenshot": ("x.svg", b"<svg onload=alert(1)>", "image/svg+xml")})
    assert bad.json()["error"]["code"] == "invalid_file"
    ok = _paid(client, org_id, h, order_id, amount="2499", files={"screenshot": ("pay.png", PNG, "image/png")})
    assert ok.status_code == 200, ok.text and ok.json()["has_screenshot"]
    [(key, (data, ctype))] = stored.items()
    assert key.startswith(f"payment-proofs/order-{order_id}/") and key.endswith(".png") and ctype == "image/png"
    att = db_session.query(SupportTicketAttachment).one()
    assert att.ticket_id == ok.json()["ticket_id"] and att.size_bytes == len(PNG)
    link = client.get(f"/api/v1/platform/support/tickets/{att.ticket_id}/attachments/{att.id}", headers=admin).json()
    assert link["url"] == f"https://r2.example/{key}?sig"
    assert "Screenshot: attached" in db_session.query(SupportTicketMessage).first().body_text


def test_razorpay_link_charges_the_discounted_amount(client, db_session, admin, monkeypatch):
    import hashlib
    import hmac
    from app.payments.razorpay import Razorpay
    monkeypatch.setenv("PAYMENT_PROVIDERS", "razorpay,upi,paypal")
    monkeypatch.setenv("RAZORPAY_KEY_ID", "rzp_test")
    monkeypatch.setenv("RAZORPAY_KEY_SECRET", "secret")
    monkeypatch.setenv("RAZORPAY_WEBHOOK_SECRET", "whsec")
    get_settings.cache_clear()
    created = []

    class FakeLinks:
        def create(self, data):
            created.append(data)
            return {"id": "plink_1", "short_url": "https://rzp.io/l/abc"}

    monkeypatch.setattr(Razorpay, "_client", lambda self: type("C", (), {"payment_link": FakeLinks()})())
    _plan(db_session)
    _coupon(client, admin, code="HALF", percent_off=50)
    org_id, h = _org(client, "rzp@example.com")
    order = _checkout(client, org_id, h, coupon="HALF").json()
    shown = client.get(f"/api/v1/developer/organizations/{org_id}/billing/orders/{order['order_id']}", headers=h).json()
    assert [m["key"] for m in shown["pay"]["methods"]] == ["razorpay", "upi"]  # PAYMENT_PROVIDERS order
    pay = client.post(f"/api/v1/developer/organizations/{org_id}/billing/orders/{order['order_id']}/pay", headers=h,
                      json={"method": "razorpay"})
    assert pay.json() == {"url": "https://rzp.io/l/abc"}
    sent = created[0]
    assert (sent["amount"], sent["currency"], sent["customer"], sent["notes"]) == (
        124950, "INR", {"email": "rzp@example.com"}, {"order_id": str(order["order_id"])})
    assert sent["callback_url"].endswith(f"/billing/orders/{order['order_id']}")
    assert client.post(f"/api/v1/developer/organizations/{org_id}/billing/orders/{order['order_id']}/pay", headers=h,
                       json={"method": "upi"}).json()["error"]["code"] == "invalid_method"  # manual: no hosted page

    body = ('{"event": "payment_link.paid", "payload": {"payment_link": {"entity": {"id": "plink_1", "currency": "INR", '
            f'"amount_paid": 124950, "notes": {{"order_id": "{order["order_id"]}"}}}}}}, '
            '"payment": {"entity": {"id": "pay_1"}}}}').encode()
    signature = hmac.new(b"whsec", body, hashlib.sha256).hexdigest()
    bad = client.post("/api/v1/billing/webhooks/razorpay", content=body, headers={"x-razorpay-signature": "forged"})
    assert bad.status_code == 400
    for _ in range(2):  # a repeated delivery is processed once
        ok = client.post("/api/v1/billing/webhooks/razorpay", content=body,
                         headers={"x-razorpay-signature": signature, "x-razorpay-event-id": "evt_1"})
        assert ok.status_code == 200
    db_session.expire_all()
    paid = db_session.query(Order).filter(Order.id == order["order_id"]).one()
    assert paid.status == "paid" and paid.method == "razorpay" and paid.payment_json["payment_id"] == "pay_1"
    assert db_session.query(Subscription).filter(Subscription.id == paid.subscription_id).one().status == "active"


def test_short_or_late_provider_payment_opens_a_ticket(client, db_session, admin, monkeypatch):
    from app.services import order_service
    _plan(db_session)
    org_id, h = _org(client, "short@example.com")
    order_id = _checkout(client, org_id, h).json()["order_id"]
    order_service.provider_paid(db_session, str(order_id), "razorpay", "INR", 100, {"payment_id": "pay_short"})
    db_session.expire_all()
    assert db_session.query(Order).filter(Order.id == order_id).one().status == "pending"
    ticket = db_session.query(SupportTicket).filter(SupportTicket.subject.like(f"Check payment for order #{order_id}%")).one()
    assert ticket.priority == "high"


def test_paypal_for_usd_orders(client, db_session, admin):
    _plan(db_session)
    org_id, h = _org(client, "usd@example.com", country="US")
    order_id = _checkout(client, org_id, h).json()["order_id"]
    shown = client.get(f"/api/v1/developer/organizations/{org_id}/billing/orders/{order_id}", headers=h).json()
    [paypal] = shown["pay"]["methods"]
    assert paypal["key"] == "paypal" and paypal["link"]["url"] == "https://paypal.me/example/29.00USD"
    assert shown["snapshot"]["gst"] is None  # outside India: no GST
    sent = _paid(client, org_id, h, order_id, method="paypal", transaction_id="8AB12345CD678901E", amount="29")
    assert sent.status_code == 200, sent.text
    assert sent.json()["method_label"] == "PayPal" and sent.json()["status"] == "awaiting_approval"


def test_new_checkout_and_expiry_release_unpaid_orders(client, db_session, admin):
    from app.services import order_service
    _plan(db_session)
    coupon = _coupon(client, admin, code="HOLD", max_redemptions=5)
    org_id, h = _org(client, "abandon@example.com")
    first = _checkout(client, org_id, h, coupon="HOLD").json()["order_id"]
    second = _checkout(client, org_id, h, coupon="HOLD").json()["order_id"]  # replaces the first
    db_session.expire_all()
    assert db_session.query(Order).filter(Order.id == first).one().status == "canceled"
    cv = db_session.query(CouponVersion).filter(CouponVersion.coupon_id == coupon["id"]).one()
    assert cv.redemptions_count == 1
    assert order_service.expire_pending(db_session, datetime.now(timezone.utc) + timedelta(days=4)) == 1
    db_session.expire_all()
    assert db_session.query(Order).filter(Order.id == second).one().status == "canceled"
    assert db_session.query(CouponVersion).filter(CouponVersion.id == cv.id).one().redemptions_count == 0


def test_trial_then_pay_replaces_the_trial(client, db_session, admin):
    _plan(db_session, "trialplan_o", trial_days=14)
    org_id, h = _org(client, "trialpay@example.com")
    trial = _checkout(client, org_id, h, plan="trialplan_o").json()
    assert trial["status"] == "trialing" and trial["order_id"] is None
    order_id = _checkout(client, org_id, h, plan="trialplan_o").json()["order_id"]  # pay before the trial ends
    _paid(client, org_id, h, order_id, amount="2499")
    client.post(f"/api/v1/platform/billing/orders/{order_id}/approve", headers=admin, json={})
    db_session.expire_all()
    subs = {s.id: s.status for s in db_session.query(Subscription).filter(Subscription.owner_id == org_id)}
    assert subs == {trial["subscription_id"]: "canceled", max(subs): "active"}
    assert _checkout(client, org_id, h).json()["error"]["code"] == "already_subscribed"


def test_orders_are_private_to_their_organization(client, db_session, admin):
    _plan(db_session)
    org_id, h = _org(client, "mine@example.com")
    order_id = _checkout(client, org_id, h).json()["order_id"]
    other_org, other_h = _org(client, "theirs@example.com")
    assert client.get(f"/api/v1/developer/organizations/{other_org}/billing/orders/{order_id}", headers=other_h).status_code == 404
    assert client.get(f"/api/v1/developer/organizations/{org_id}/billing/orders/{order_id}", headers=other_h).status_code in (403, 404)
    listed = client.get(f"/api/v1/developer/organizations/{org_id}/billing/orders", headers=h).json()
    assert [o["id"] for o in listed] == [order_id] and "pay" not in listed[0]


def test_gst_rate_comes_from_the_environment(client, db_session, admin, monkeypatch):
    monkeypatch.setenv("GST_RATE_PERCENT", "12")
    get_settings.cache_clear()
    assert client.get("/api/v1/platform/plan-catalog", headers=admin).json()["gst_rate_percent"] == 12
    assert client.get("/api/v1/public/pricing").json()["gst_rate_percent"] == 12
    _plan(db_session, inr=112000)
    org_id, h = _org(client, "gst12@example.com")
    order = client.get(f"/api/v1/developer/organizations/{org_id}/billing/orders/{_checkout(client, org_id, h).json()['order_id']}",
                       headers=h).json()
    assert order["snapshot"]["gst"] == {"rate_percent": 12, "base": 100000, "gst": 12000}
