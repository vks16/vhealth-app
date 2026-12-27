"""Plan editor: price grid rules, GST split, versions that lock once used,
public/private and active/inactive plans, delete only when unused, quarterly checkout."""
from __future__ import annotations

from app.services.pricing_service import gst_split
from tests.conftest import auth_headers

PW = "StrongPass123!"
GRID = {"inr": {"month": 249900, "quarter": 699900}, "usd": {"month": 2900, "quarter": 7900}}


def _dev(client, email):
    client.post("/api/v1/account/signup", json={"email": email, "password": PW, "full_name": "Dev"})
    h = auth_headers(client.post("/api/v1/account/login", json={"email": email, "password": PW}).json()["access_token"])
    org_id = client.post("/api/v1/developer/organizations", headers=h, json={"name": f"Org {email}", "billing_country": "IN"}).json()["id"]
    return h, org_id


def _checkout(client, h, org_id, code, interval="month"):
    return client.post(f"/api/v1/developer/organizations/{org_id}/billing/checkout", headers=h, json={
        "org_id": org_id, "plan_code": code, "interval": interval,
        "success_url": "https://console.example.com/billing?checkout=success",
        "cancel_url": "https://console.example.com/billing?checkout=cancelled",
    })


def _new_plan(client, admin, code="growth", trial_days=14, prices=GRID):
    plan = client.post("/api/v1/platform/plans", headers=admin, json={"code": code, "name": code.title(), "audience": "developer"})
    assert plan.status_code == 200, plan.text
    draft = plan.json()["versions"][0]
    saved = client.put(f"/api/v1/platform/plans/versions/{draft['id']}", headers=admin, json={
        "limits": {"mau": 5000, "apps": None}, "features": {"server_ai": True}, "trial_days": trial_days, "prices": prices,
    })
    assert saved.status_code == 200, saved.text
    assert client.post(f"/api/v1/platform/plans/versions/{draft['id']}/publish", headers=admin).status_code == 200
    return plan.json()["id"], draft["id"]


def test_gst_split_adds_up():
    assert gst_split(249900) == (211780, 38120)
    assert gst_split(118) == (100, 18)
    for amount in (0, 1, 99, 100, 899900, 12345678):
        base, gst = gst_split(amount)
        assert base + gst == amount and abs(base * 118 - amount * 100) <= 59


def test_catalog_and_price_rules(client, admin_token):
    admin = auth_headers(admin_token)
    catalog = client.get("/api/v1/platform/plan-catalog", headers=admin).json()
    assert catalog["intervals"] == ["month", "quarter", "year"] and catalog["gst_rate_percent"] == 18
    assert {"apps", "logs", "storage_bytes"} <= {l["key"] for l in catalog["limits"]}
    assert {f["key"] for f in catalog["features"]} == {"server_ai", "white_label", "own_database"}

    plan = client.post("/api/v1/platform/plans", headers=admin, json={"code": "rules", "name": "Rules"}).json()
    vid = plan["versions"][0]["id"]
    save = lambda **body: client.put(f"/api/v1/platform/plans/versions/{vid}", headers=admin, json={"limits": {}, "features": {}, **body})  # noqa: E731
    assert save(prices={}).json()["error"]["code"] == "invalid_prices"                      # nothing offered
    half = save(prices={"inr": {"quarter": 699900}})
    assert half.status_code == 422 and "USD" in half.json()["error"]["message"]              # interval needs both
    assert save(prices={"inr": {"week": 1}, "usd": {"week": 1}}).status_code == 422           # unknown interval
    assert save(prices={"inr": {"month": -1}, "usd": {"month": 1}}).status_code == 422        # negative
    assert save(prices=GRID, limits={"seats": 3}).json()["error"]["code"] == "invalid_limits"
    assert save(prices=GRID, features={"sso": True}).json()["error"]["code"] == "invalid_features"
    # Blank = not sold; 0 = free. A free yearly-only plan is valid.
    ok = save(prices={"inr": {"year": 0, "month": None}, "usd": {"year": 0}})
    assert ok.status_code == 200, ok.text
    assert ok.json()["versions"][0]["prices"] == {"inr": {"year": 0}, "usd": {"year": 0}}
    # Publishing needs a valid grid; an empty new draft can't go live.
    empty = client.post("/api/v1/platform/plans", headers=admin, json={"code": "empty", "name": "Empty"}).json()
    assert client.post(f"/api/v1/platform/plans/versions/{empty['versions'][0]['id']}/publish", headers=admin).status_code == 422


def test_versions_lock_once_used(client, admin_token):
    admin = auth_headers(admin_token)
    plan_id, v1 = _new_plan(client, admin)
    detail = client.get(f"/api/v1/platform/plans/{plan_id}", headers=admin).json()
    assert detail["status"] == "active" and detail["versions"][0]["inr_gst"]["month"] == {"base": 211780, "gst": 38120}

    h, org_id = _dev(client, "buyer@example.com")
    sub = _checkout(client, h, org_id, "growth", "quarter")
    assert sub.status_code == 200, sub.text
    read = client.get(f"/api/v1/developer/organizations/{org_id}/billing/subscription", headers=h).json()
    assert read["interval"] == "quarter"

    locked = client.put(f"/api/v1/platform/plans/versions/{v1}", headers=admin,
                        json={"limits": {}, "features": {}, "prices": GRID})
    assert locked.status_code == 409 and locked.json()["error"]["details"] == {"subscriptions": 1}

    copied = client.post(f"/api/v1/platform/plans/{plan_id}/versions/copy", headers=admin).json()
    v2 = copied["versions"][0]
    assert v2["version"] == 2 and v2["status"] == "draft" and v2["prices"] == GRID and v2["limits"]["apps"] is None
    raised = {"inr": {"month": 299900}, "usd": {"month": 3500}}
    assert client.put(f"/api/v1/platform/plans/versions/{v2['id']}", headers=admin,
                      json={"limits": {}, "features": {}, "trial_days": 0, "prices": raised}).status_code == 200
    assert client.post(f"/api/v1/platform/plans/versions/{v2['id']}/publish", headers=admin).status_code == 200
    after = client.get(f"/api/v1/platform/plans/{plan_id}", headers=admin).json()
    assert after["current_version_id"] == v2["id"]
    assert [v["subscriptions"] for v in after["versions"]] == [0, 1]  # existing customer stays on v1

    # A used plan can't be deleted, only made inactive; inactive plans aren't sold.
    assert client.delete(f"/api/v1/platform/plans/{plan_id}", headers=admin).status_code == 409
    assert client.patch(f"/api/v1/platform/plans/{plan_id}", headers=admin, json={"status": "inactive"}).status_code == 200
    h2, org2 = _dev(client, "late@example.com")
    assert _checkout(client, h2, org2, "growth").status_code == 404
    assert client.get(f"/api/v1/developer/organizations/{org_id}/billing/subscription", headers=h).json()["status"] == "trialing"


def test_private_plans_and_delete(client, admin_token):
    admin = auth_headers(admin_token)
    plan_id, _ = _new_plan(client, admin, code="acme_custom")
    assert client.patch(f"/api/v1/platform/plans/{plan_id}", headers=admin,
                        json={"visibility": "private", "allowed_emails": [" Chosen@Example.com "]}).status_code == 200

    client.post("/api/v1/platform/pricing/publish", headers=admin)
    public = client.get("/api/v1/public/pricing").json()
    assert "acme_custom" not in [p["code"] for p in public["plans"]]

    other_h, other_org = _dev(client, "other@example.com")
    assert client.get("/api/v1/developer/plans/acme_custom", headers=other_h).status_code == 404
    assert _checkout(client, other_h, other_org, "acme_custom").status_code == 404

    chosen_h, chosen_org = _dev(client, "chosen@example.com")
    offer = client.get("/api/v1/developer/plans/acme_custom", headers=chosen_h)
    assert offer.status_code == 200 and offer.json()["prices"] == GRID
    assert _checkout(client, chosen_h, chosen_org, "acme_custom").status_code == 200

    unused_id, _ = _new_plan(client, admin, code="unused")
    assert client.delete(f"/api/v1/platform/plans/{unused_id}", headers=admin).status_code == 204
    assert client.get(f"/api/v1/platform/plans/{unused_id}", headers=admin).status_code == 404
    actions = [e["action"] for e in client.get("/api/v1/platform/system/audit?limit=50", headers=admin).json()["items"]]
    for action in ("plan_created", "plan_version_saved", "plan_updated", "plan_deleted"):
        assert action in actions
