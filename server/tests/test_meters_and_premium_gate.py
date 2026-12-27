from __future__ import annotations

import json

from app.models.platform import UsageMeter, User
from app.services import llm_service
from tests.conftest import auth_headers, register_user


def test_free_and_capacity_blocked_from_server_ai_without_llm_call(client, db_session, monkeypatch):
    async def _forbid_llm(*_args, **_kwargs):
        raise AssertionError("Server LLM client must NEVER be called for non-Premium tiers")

    monkeypatch.setattr(llm_service, "_call_openai_compat", _forbid_llm)

    free_user = register_user(client, "free@example.com", "StrongPass123!")
    h_free = auth_headers(free_user["access_token"])

    for method, path, body in [
        ("POST", "/api/v1/meals/log-text", {"text": "2 rotis and dal"}),
        ("POST", "/api/v1/exercises/log-text", {"text": "ran 5k in 30m"}),
        ("GET", "/api/v1/recommendations/daily", None),
        ("POST", "/api/v1/plans/meals/generate", {"days": 3}),
        ("POST", "/api/v1/plans/health/generate", {"days": 7}),
        ("PUT", "/api/v1/settings/branding", {"brand_display_name": "Acme Health"}),
    ]:
        r = client.request(method, path, headers=h_free, json=body)
        assert r.status_code == 403, f"Expected 403 on {path}, got {r.status_code}: {r.text}"
        assert r.json()["error"]["code"] == "premium_required"

    # Upgrade to Capacity -> still zero server AI
    u = db_session.query(User).filter(User.email == "free@example.com").first()
    u.plan_tier = "capacity"
    db_session.commit()

    cap_denied = client.post("/api/v1/meals/log-text", headers=h_free, json={"text": "apple"})
    assert cap_denied.status_code == 403
    assert cap_denied.json()["error"]["code"] == "premium_required"


def test_platform_capacity_limit_enforced_and_recoverable_on_delete(client, db_session):
    free_user = register_user(client, "cap@example.com", "StrongPass123!")
    h = auth_headers(free_user["access_token"])

    # Fast-forward meter to 199 logs out of 200
    meter = db_session.query(UsageMeter).filter(UsageMeter.user_id == free_user["user"]["id"]).first()
    meter.meal_logs_count = 199
    db_session.commit()

    ok = client.post("/api/v1/meals/nutrients", headers=h, json={"calories_kcal": 150})
    assert ok.status_code == 201
    meal_id = ok.json()["meal"]["id"]

    blocked = client.post(
        "/api/v1/exercises",
        headers=h,
        json={"activity_name": "walk", "calories_burned_kcal": 100},
    )
    assert blocked.status_code == 403
    assert blocked.json()["error"]["code"] == "capacity_exceeded"

    # Deleting 1 meal frees a slot
    assert client.delete(f"/api/v1/meals/{meal_id}", headers=h).status_code == 204
    ok2 = client.post(
        "/api/v1/exercises",
        headers=h,
        json={"activity_name": "walk", "calories_burned_kcal": 100},
    )
    assert ok2.status_code == 201


def test_premium_llm_parse_retry_failure_and_verified_export(client, db_session, monkeypatch):
    prem = register_user(client, "prem@example.com", "StrongPass123!")
    h = auth_headers(prem["access_token"])

    u = db_session.query(User).filter(User.email == "prem@example.com").first()
    u.plan_tier = "premium"
    u.is_admin = True
    db_session.commit()

    calls = {"n": 0}

    async def _mock_repair_then_ok(_messages):
        calls["n"] += 1
        if calls["n"] == 1:
            return {"choices": [{"message": {"content": "not valid json"}}]}
        payload = {
            "meal_category": "lunch",
            "eaten_at_local": None,
            "items": [
                {
                    "cleaned_food_name": "Paneer Bhurji",
                    "portion_text": "1 bowl",
                    "estimated_grams": 180,
                    "calories_kcal": 340,
                    "protein_g": 22,
                    "carbs_g": 8,
                    "fat_g": 24,
                    "fiber_g": 2,
                    "micronutrients": {},
                    "coaching_note": "Good protein",
                }
            ],
        }
        return {"choices": [{"message": {"content": f"```json\n{json.dumps(payload)}\n```"}}]}

    monkeypatch.setattr(llm_service, "_call_openai_compat", _mock_repair_then_ok)

    res = client.post("/api/v1/meals/log-text", headers=h, json={"text": "1 bowl paneer bhurji"})
    assert res.status_code == 201
    assert calls["n"] == 2  # Verified 1 corrective retry succeeded
    meal = res.json()["meal"]
    assert meal["entry_source"] == "llm"
    item_id = meal["items"][0]["id"]

    # Also log a manual meal and verify it -> must be excluded from ML verified-meals export
    manual_meal = client.post("/api/v1/meals/nutrients", headers=h, json={"calories_kcal": 200}).json()["meal"]
    assert client.post(
        f"/api/v1/meals/items/{manual_meal['items'][0]['id']}/verify",
        headers=h,
        json={"calories_kcal": 200},
    ).status_code == 200

    # Verify the LLM item & promote to catalog
    ver = client.post(
        f"/api/v1/meals/items/{item_id}/verify",
        headers=h,
        json={"calories_kcal": 360, "protein_g": 24, "carbs_g": 8, "fat_g": 24, "fiber_g": 2, "promote_to_catalog": True},
    )
    assert ver.status_code == 200
    assert ver.json()["is_verified"] is True

    # Export verified-meals JSONL -> only LLM API row, PII stripped
    exp = client.get("/api/v1/admin/exports/verified-meals?format=jsonl", headers=h)
    assert exp.status_code == 200
    lines = [json.loads(line) for line in exp.text.strip().splitlines()]
    assert len(lines) == 1
    assert lines[0]["meal_log_id"] == meal["id"]
    assert "email" not in lines[0]

    # Double invalid JSON -> 503 with parse_status=failed
    async def _always_bad(_messages):
        return {"choices": [{"message": {"content": "still broken"}}]}

    monkeypatch.setattr(llm_service, "_call_openai_compat", _always_bad)
    fail_res = client.post("/api/v1/exercises/log-text", headers=h, json={"text": "ran 3km"})
    assert fail_res.status_code == 503
    assert fail_res.json()["error"]["code"] == "llm_invalid_json"


def test_oauth_app_server_ai_uses_org_entitlements_and_credits(client, db_session, monkeypatch):
    from datetime import timedelta

    from app.core.security import utcnow
    from app.models.billing import BillingAccount, Subscription
    from app.models.oauth import AppAuthorization
    from app.models.pricing import Plan, PlanPrice, PlanVersion
    from app.services import metering_service, oauth_service, organization_service

    async def _forbid_llm(*_args, **_kwargs):
        raise AssertionError("Server LLM must not be called when org lacks server_ai")

    monkeypatch.setattr(llm_service, "_call_openai_compat", _forbid_llm)

    # Developer owns an organization (initially on Free / dev_free -> no server_ai)
    dev_reg = register_user(client, "dev-ai@example.com", "StrongPass123!")
    dev = db_session.query(User).filter(User.id == dev_reg["user"]["id"]).one()
    org = organization_service.create_organization(db_session, dev, "AI Org", "US")
    app, _ = organization_service.create_app(
        db_session, org.id, dev.id, "AI App", ["https://app.example/cb"], ["profile:read", "nutrition:write"]
    )

    # End user is personally Premium, yet calling via dev_free org app must be refused (403 premium_required)
    end_reg = register_user(client, "end-ai@example.com", "StrongPass123!")
    end_user = db_session.query(User).filter(User.id == end_reg["user"]["id"]).one()
    end_user.plan_tier = "premium"
    db_session.commit()

    db_session.add(AppAuthorization(app_id=app.id, user_id=end_user.id, scopes_json=["profile:read", "nutrition:write"]))
    db_session.commit()
    token, _ = oauth_service.create_oauth_access_token(
        subject=str(end_user.id),
        client_id=app.client_id,
        org_id=org.id,
        scopes=["profile:read", "nutrition:write"],
    )
    app_h = auth_headers(token)

    denied = client.post("/api/v1/meals/log-text", headers=app_h, json={"text": "1 banana"})
    assert denied.status_code == 403
    assert denied.json()["error"]["code"] == "premium_required"

    # Subscribe org to a plan with server_ai and a tight 5-credit AI quota; downgrade end user back to Free
    end_user.plan_tier = "free"
    plan = Plan(code="launch_ai_test", name="Launch Test", audience="developer", status="active")
    db_session.add(plan)
    db_session.flush()
    pv = PlanVersion(
        plan_id=plan.id,
        version=1,
        status="published",
        limits_json={"ai_credits_month": 5, "rest_requests_day": 2000},
        features_json={"server_ai": True},
        trial_days=0,
    )
    db_session.add(pv)
    db_session.flush()
    price = PlanPrice(plan_version_id=pv.id, provider="manual", currency="usd", interval="month", unit_amount=2900, active=True)
    db_session.add(price)
    db_session.flush()
    ba = BillingAccount(owner_type="organization", owner_id=org.id, provider="manual", currency="usd", address_json={}, status="active")
    db_session.add(ba)
    db_session.flush()
    now = utcnow()
    db_session.add(
        Subscription(
            owner_type="organization",
            owner_id=org.id,
            plan_version_id=pv.id,
            plan_price_id=price.id,
            billing_account_id=ba.id,
            provider="manual",
            status="active",
            currency="usd",
            interval="month",
            unit_amount=2900,
            current_period_start=now,
            current_period_end=now + timedelta(days=30),
        )
    )
    db_session.commit()

    async def _mock_llm(messages):
        if "meal_suggestions" in messages[0]["content"]:
            return {
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "summary": "Balanced day",
                                    "meal_suggestions": ["Yogurt"],
                                    "exercise_suggestion": "Walk 20m",
                                    "disclaimer": "Not medical advice",
                                }
                            )
                        }
                    }
                ]
            }
        return {
            "choices": [
                {
                    "message": {
                        "content": json.dumps(
                            {
                                "meal_category": "snack",
                                "eaten_at_local": None,
                                "items": [{"cleaned_food_name": "Banana", "calories_kcal": 105}],
                            }
                        )
                    }
                }
            ]
        }

    monkeypatch.setattr(llm_service, "_call_openai_compat", _mock_llm)

    # Free end-user calling via Launch-enabled org app succeeds and charges org ai_credit (weight 5 -> hits cap 5)
    rec = client.get("/api/v1/recommendations/daily", headers=app_h)
    assert rec.status_code == 200, rec.text
    assert metering_service.get_counter(db_session, org.id, None, None, "ai_credit", "month") == 5

    # Next AI call exceeds the org's 5-credit limit -> 429 llm_quota_exceeded
    over = client.post("/api/v1/meals/log-text", headers=app_h, json={"text": "1 banana"})
    assert over.status_code == 429
    assert over.json()["error"]["code"] == "llm_quota_exceeded"
