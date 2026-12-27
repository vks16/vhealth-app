from __future__ import annotations


def test_public_pricing_empty(client):
    resp = client.get("/api/v1/public/pricing")
    assert resp.status_code == 200
    data = resp.json()
    assert "plans" in data
    assert isinstance(data["plans"], list)


def test_create_and_publish_plan(client, admin_token):
    headers = {"Authorization": f"Bearer {admin_token}"}

    # Create plan
    resp = client.post("/api/v1/platform/plans", json={
        "code": "test_plan",
        "name": "Test Plan",
        "audience": "developer",
    }, headers=headers)
    assert resp.status_code == 200
    plan_id = resp.json()["id"]

    # Create version
    resp = client.post(f"/api/v1/platform/plans/{plan_id}/versions", json={
        "limits": {"mau": 1000, "api_requests_month": 25000},
        "features": {"server_ai": False},
        "trial_days": 14,
    }, headers=headers)
    assert resp.status_code == 200
    version_id = resp.json()["id"]

    # Add price
    resp = client.post(f"/api/v1/platform/plans/versions/{version_id}/prices", json={
        "provider": "manual",
        "currency": "usd",
        "interval": "month",
        "unit_amount": 2900,
    }, headers=headers)
    assert resp.status_code == 200
    # Every offered interval needs both currencies.
    resp = client.post(f"/api/v1/platform/plans/versions/{version_id}/prices", json={
        "provider": "manual", "currency": "inr", "interval": "month", "unit_amount": 249900,
    }, headers=headers)
    assert resp.status_code == 200

    # Publish version
    resp = client.post(f"/api/v1/platform/plans/versions/{version_id}/publish", headers=headers)
    assert resp.status_code == 200
    assert resp.json()["status"] == "published"

    # Publish pricing
    resp = client.post("/api/v1/platform/pricing/publish", headers=headers)
    assert resp.status_code == 200
    pub_id = resp.json()["id"]

    # Check public pricing
    resp = client.get("/api/v1/public/pricing")
    assert resp.status_code == 200
    data = resp.json()
    assert len(data["plans"]) >= 1
    assert any(p["code"] == "test_plan" for p in data["plans"])
    assert data["publication_id"] == pub_id

    # Check pinned publication
    resp = client.get(f"/api/v1/public/pricing/{pub_id}")
    assert resp.status_code == 200
    assert resp.json()["publication_id"] == pub_id


def test_create_coupon(client, admin_token):
    headers = {"Authorization": f"Bearer {admin_token}"}
    resp = client.post("/api/v1/platform/coupons", json={
        "code": "launch50", "name": "Launch 50% off", "discount_type": "percent", "percent_off": 50, "currency": "inr",
    }, headers=headers)
    assert resp.status_code == 200, resp.text
    assert resp.json()["code"] == "LAUNCH50" and resp.json()["status"] == "active"
    assert client.post("/api/v1/platform/coupons", json={
        "code": "LAUNCH50", "name": "dup", "discount_type": "percent", "percent_off": 10, "currency": "inr",
    }, headers=headers).status_code == 409

def test_publish_pricing_dispatches_web_rebuild(client, admin_token, monkeypatch):
    import httpx

    from app.core.config import get_settings

    monkeypatch.setenv("GITHUB_DISPATCH_TOKEN", "ghp_test")
    monkeypatch.setenv("GITHUB_REPO", "example/website")
    get_settings.cache_clear()
    headers = {"Authorization": f"Bearer {admin_token}"}
    calls = []

    def fake_post(url, **kwargs):
        calls.append((url, kwargs))
        return httpx.Response(204, request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx, "post", fake_post)
    resp = client.post("/api/v1/platform/pricing/publish", headers=headers)
    assert resp.status_code == 200
    pub = resp.json()
    url, kwargs = calls[0]
    assert url == "https://api.github.com/repos/example/website/dispatches"
    assert kwargs["headers"]["Authorization"] == "Bearer ghp_test"
    assert kwargs["json"] == {
        "event_type": "pricing-published",
        "client_payload": {"publication_id": pub["id"], "version": pub["version"], "hash": pub["hash"]},
    }

    # GitHub being down must not fail a publication that is already committed
    def down(url, **kwargs):
        raise httpx.ConnectError("unreachable")

    monkeypatch.setattr(httpx, "post", down)
    resp = client.post("/api/v1/platform/pricing/publish", headers=headers)
    assert resp.status_code == 200
    assert client.get("/api/v1/public/pricing").json()["publication_id"] == resp.json()["id"]
