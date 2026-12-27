"""Limits come from the owner's plan, capped by the platform ceiling."""
from __future__ import annotations

from app.models.pricing import Plan, PlanVersion
from app.services import settings_service
from tests.conftest import auth_headers, register_user


def _set_personal_limits(db, code: str, **limits) -> None:
    plan = db.query(Plan).filter(Plan.code == code, Plan.audience == "personal").one()
    pv = db.query(PlanVersion).filter(PlanVersion.id == plan.current_version_id).one()
    pv.limits_json = {**(pv.limits_json or {}), **limits}
    db.commit()


def _log_meal(client, h):
    return client.post("/api/v1/meals/nutrients", headers=h, json={"calories_kcal": 300, "label": "Oats"})


def test_write_caps_follow_the_plan(client, db_session):
    _set_personal_limits(db_session, "free", logs=1)
    h = auth_headers(register_user(client, "cap@example.com")["access_token"])
    assert _log_meal(client, h).status_code == 201
    blocked = _log_meal(client, h)
    assert blocked.status_code == 403 and blocked.json()["error"]["code"] == "capacity_exceeded"
    assert blocked.json()["error"]["details"]["logs_limit"] == 1
    usage = client.get("/api/v1/usage", headers=h).json()["meters"]
    assert usage["logs_limit"] == 1 and usage["logs_count"] == 1


def test_unlimited_plan_is_still_capped_by_the_ceiling(client, db_session):
    _set_personal_limits(db_session, "free", logs=None)  # unlimited
    h = auth_headers(register_user(client, "ceiling@example.com")["access_token"])
    assert client.get("/api/v1/usage", headers=h).json()["meters"]["logs_limit"] is None
    assert _log_meal(client, h).status_code == 201

    settings_service.set_setting(db_session, "limits.ceiling", {"logs": 1}, value_type="json", category="limits")
    assert client.get("/api/v1/usage", headers=h).json()["meters"]["logs_limit"] == 1
    assert _log_meal(client, h).status_code == 403


def test_daily_api_limit_follows_the_plan(client, db_session):
    _set_personal_limits(db_session, "free", rest_requests_day=3)
    h = auth_headers(register_user(client, "daily@example.com")["access_token"])
    assert [client.get("/api/v1/auth/me", headers=h).status_code for _ in range(3)] == [200, 200, 200]
    over = client.get("/api/v1/auth/me", headers=h)
    assert over.status_code == 429


def test_apps_per_organization(client, db_session):
    h = auth_headers(register_user(client, "apps@example.com")["access_token"])
    org_id = client.post("/api/v1/developer/organizations", headers=h, json={"name": "Acme", "billing_country": "IN"}).json()["id"]

    def create(n):
        return client.post(f"/api/v1/developer/organizations/{org_id}/apps", headers=h,
                           json={"name": f"App {n}", "redirect_uris": ["https://acme.example/cb"], "scopes": ["profile:read"]})

    first, second = create(1), create(2)
    assert first.status_code == 200 and second.status_code == 200
    third = create(3)  # no plan: the default allows 2
    assert third.status_code == 403 and third.json()["error"]["code"] == "plan_limit_reached"
    assert third.json()["error"]["details"] == {"limit": "apps", "allowed": 2, "current": 2}

    # A disabled app frees its slot.
    assert client.post(f"/api/v1/developer/organizations/{org_id}/apps/{first.json()['id']}/disable", headers=h).status_code == 200
    assert create(4).status_code == 200
