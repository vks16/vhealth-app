"""Checkout rules, trial expiry and the seed-pricing command. Orders and payments are in test_orders.py."""
from __future__ import annotations

from datetime import timedelta


from app.cli import seed_pricing
from app.core.security import utcnow
from app.models.billing import Subscription
from app.models.pricing import Plan, PlanPrice

PASSWORD = "StrongPass123!"
CONSOLE = "https://console.example.com/billing"


def _owner(client, email="billing-owner@example.com", country="US"):
    client.post("/api/v1/account/signup", json={"email": email, "password": PASSWORD, "full_name": "Owner"})
    token = client.post("/api/v1/account/login", json={"email": email, "password": PASSWORD}).json()["access_token"]
    h = {"Authorization": f"Bearer {token}"}
    org_id = client.post("/api/v1/developer/organizations", json={"name": "Pay Co", "billing_country": country},
                         headers=h).json()["id"]
    return h, org_id


def _checkout(client, h, org_id, plan="launch"):
    return client.post(f"/api/v1/developer/organizations/{org_id}/billing/checkout", headers=h, json={
        "org_id": org_id, "plan_code": plan, "interval": "month",
        "success_url": f"{CONSOLE}?checkout=success", "cancel_url": f"{CONSOLE}?checkout=cancelled",
    })


def test_seed_pricing_is_idempotent_and_publishes(client, db_session):
    log = seed_pricing(db_session)
    assert "created plan launch" in log and any("pricing publication" in x for x in log)
    again = seed_pricing(db_session)
    assert not any(x.startswith("created plan") for x in again)
    plans = client.get("/api/v1/public/pricing").json()["plans"]
    dev = {p["code"]: p for p in plans if p["audience"] == "developer"}
    assert set(dev) == {"dev_free", "launch", "scale"} and dev["launch"]["trial_days"] == 14


def test_card_free_trial_then_paying_needs_a_payment_method(client, db_session):
    seed_pricing(db_session)
    h, org_id = _owner(client)
    first = _checkout(client, h, org_id)
    assert first.status_code == 200, first.text
    assert first.json()["status"] == "trialing" and first.json()["order_id"] is None
    again = _checkout(client, h, org_id, plan="scale")  # paying during the trial is allowed, but nothing takes money
    assert again.status_code == 503 and again.json()["error"]["code"] == "payments_not_configured"


def test_paid_plan_without_trial_or_provider_is_refused(client, db_session):
    seed_pricing(db_session)
    launch = db_session.query(Plan).filter(Plan.code == "launch").first()
    from app.models.pricing import PlanVersion
    db_session.query(PlanVersion).filter(PlanVersion.id == launch.current_version_id).update({"trial_days": 0})
    db_session.commit()
    h, org_id = _owner(client, "notrial@example.com")
    resp = _checkout(client, h, org_id)
    assert resp.status_code == 503 and resp.json()["error"]["code"] == "payments_not_configured"
    assert db_session.query(Subscription).count() == 0


def test_return_urls_must_be_the_console(client, db_session):
    seed_pricing(db_session)
    h, org_id = _owner(client, "returnurl@example.com")
    resp = client.post(f"/api/v1/developer/organizations/{org_id}/billing/checkout", headers=h, json={
        "org_id": org_id, "plan_code": "launch", "success_url": "https://evil.example/ok", "cancel_url": f"{CONSOLE}",
    })
    assert resp.status_code == 422


def test_trial_expiry_rules(client, db_session):
    from app.worker import job_expire_trials
    seed_pricing(db_session)
    h, org_id = _owner(client, "expiry@example.com")
    sub_id = _checkout(client, h, org_id).json()["subscription_id"]
    sub = db_session.query(Subscription).filter(Subscription.id == sub_id).one()
    sub.trial_ends_at = utcnow() - timedelta(minutes=1)
    db_session.commit()
    assert job_expire_trials(db_session) == 1
    db_session.expire_all()
    ended = db_session.query(Subscription).filter(Subscription.id == sub_id).one()
    assert ended.status == "canceled" and ended.ended_at is not None  # no card: back to free
    # A new checkout after the trial is an order to pay (no second trial); here nothing takes money yet.
    assert _checkout(client, h, org_id).json()["error"]["code"] == "payments_not_configured"


def test_personal_paid_plan_is_not_granted_for_free(client, db_session):
    """Personal checkout must not activate Premium without payment."""
    from app.models.pricing import PlanVersion
    premium = db_session.query(Plan).filter(Plan.code == "premium", Plan.audience == "personal").first()
    assert premium is not None and premium.current_version_id  # from the backfill migration
    pv = db_session.query(PlanVersion).filter(PlanVersion.id == premium.current_version_id).one()
    priced = db_session.query(PlanPrice).filter(PlanPrice.plan_version_id == pv.id, PlanPrice.interval == "month").first()
    assert priced is not None and priced.unit_amount > 0
    pv.trial_days = 0  # with a trial it would (correctly) start a card-free trial
    db_session.commit()
    client.post("/api/v1/account/signup", json={"email": "personal@example.com", "password": PASSWORD, "full_name": "P"})
    token = client.post("/api/v1/account/login", json={"email": "personal@example.com", "password": PASSWORD}).json()["access_token"]
    resp = client.post("/api/v1/billing/checkout", headers={"Authorization": f"Bearer {token}"}, json={
        "plan_code": "premium", "interval": "month",
        "success_url": "https://api.example.com/account", "cancel_url": "https://api.example.com/account",
    })
    assert resp.status_code == 503 and resp.json()["error"]["code"] == "payments_not_configured"
    assert db_session.query(Subscription).filter(Subscription.owner_type == "user").count() == 0
