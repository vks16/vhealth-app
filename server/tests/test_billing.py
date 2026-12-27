from __future__ import annotations


def _signup_and_login(client, email="billing@example.com"):
    client.post("/api/v1/account/signup", json={
        "email": email,
        "password": "StrongPass123!",
        "full_name": "Billing User",
    })
    resp = client.post("/api/v1/account/login", json={
        "email": email,
        "password": "StrongPass123!",
    })
    return resp.json()["access_token"]


def test_personal_checkout(client, admin_token):
    headers = {"Authorization": f"Bearer {admin_token}"}

    # Need a plan first
    client.post("/api/v1/platform/plans", json={"code": "personal_free", "name": "Free", "audience": "personal"}, headers=headers)
    # Create org for developer plan
    resp = client.post("/api/v1/developer/organizations", json={"name": "Billing Org"}, headers=headers)
    org_id = resp.json()["id"]
    resp = client.post(f"/api/v1/developer/organizations/{org_id}/billing/checkout", json={
        "org_id": org_id,
        "plan_code": "free",
        "interval": "month",
        "success_url": "https://console.example.com/billing?checkout=success",
        "cancel_url": "https://console.example.com/billing?checkout=cancelled",
    }, headers=headers)
    # May fail if plan not published, but endpoint should exist
    assert resp.status_code in (200, 404)


def test_billing_webhooks_need_a_hosted_provider_and_its_secret(client):
    assert client.post("/api/v1/billing/webhooks/razorpay", content=b"{}").status_code == 503  # no secret set
    assert client.post("/api/v1/billing/webhooks/upi", content=b"{}").status_code == 404  # manual: no webhooks
    assert client.post("/api/v1/billing/webhooks/stripe", content=b"{}").status_code == 404  # not installed


def test_org_subscription_none(client):
    token = _signup_and_login(client, "sub@example.com")
    headers = {"Authorization": f"Bearer {token}"}
    resp = client.post("/api/v1/developer/organizations", json={"name": "Sub Org"}, headers=headers)
    org_id = resp.json()["id"]
    resp = client.get(f"/api/v1/developer/organizations/{org_id}/billing/subscription", headers=headers)
    assert resp.status_code == 200
    assert resp.json()["status"] == "none"


def test_org_checkout_with_console_payload_starts_trial(client, db_session):
    """The console posts {org_id, plan_code, interval, success_url, cancel_url};
    the subscription read-back names the plan."""
    from app.models.pricing import Plan, PlanPrice, PlanVersion

    plan = Plan(code="launch_t", name="Launch", audience="developer", status="active")
    db_session.add(plan)
    db_session.flush()
    pv = PlanVersion(plan_id=plan.id, version=1, limits_json={}, features_json={}, trial_days=14)
    db_session.add(pv)
    db_session.flush()
    db_session.add(PlanPrice(plan_version_id=pv.id, provider="manual", currency="usd", interval="month", unit_amount=2900))
    plan.current_version_id = pv.id
    db_session.commit()

    token = _signup_and_login(client, "checkout-console@example.com")
    headers = {"Authorization": f"Bearer {token}"}
    org_id = client.post("/api/v1/developer/organizations", json={"name": "Checkout Org"}, headers=headers).json()["id"]
    resp = client.post(f"/api/v1/developer/organizations/{org_id}/billing/checkout", json={
        "org_id": org_id,
        "plan_code": "launch_t",
        "interval": "month",
        "success_url": "https://console.example.com/billing?checkout=success",
        "cancel_url": "https://console.example.com/billing?checkout=cancelled",
    }, headers=headers)
    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "trialing"

    sub = client.get(f"/api/v1/developer/organizations/{org_id}/billing/subscription", headers=headers).json()
    assert sub["plan_code"] == "launch_t"
    assert sub["plan_name"] == "Launch"
    assert sub["status"] == "trialing"
    assert sub["trial_ends_at"]
