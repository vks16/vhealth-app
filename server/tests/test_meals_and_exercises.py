from __future__ import annotations

from app.services import llm_service
from tests.conftest import auth_headers, register_user


def test_structured_meals_nutrients_exercises_zero_llm(client, monkeypatch):
    # Guarantee Free/structured paths never touch server LLM client
    async def _forbid_llm(*_args, **_kwargs):
        raise AssertionError("Server LLM must never be invoked on structured endpoints")

    monkeypatch.setattr(llm_service, "_call_openai_compat", _forbid_llm)

    user = register_user(client, "tracker@example.com", "StrongPass123!", timezone="Asia/Kolkata")
    headers = auth_headers(user["access_token"])

    # Set daily calorie & protein targets
    prof = client.patch(
        "/api/v1/profile",
        headers=headers,
        json={"daily_calorie_target_kcal": 2000, "daily_protein_target_g": 150, "diet_type": "vegetarian"},
    )
    assert prof.status_code == 200
    assert prof.json()["diet_type"] == "vegetarian"

    # Structured meal
    m1 = client.post(
        "/api/v1/meals",
        headers={**headers, "Idempotency-Key": "idem-meal-1"},
        json={
            "eaten_at": "2026-11-27T07:30:00Z",
            "meal_category": "lunch",
            "external_id": "sync-m1",
            "note": "Homemade lunch",
            "items": [
                {
                    "cleaned_food_name": "roti",
                    "portion_text": "2 rotis",
                    "estimated_grams": 80,
                    "calories_kcal": 220,
                    "protein_g": 6,
                    "carbs_g": 40,
                    "fat_g": 4,
                    "fiber_g": 3,
                }
            ],
        },
    )
    assert m1.status_code == 201
    body1 = m1.json()
    assert body1["meal"]["entry_source"] == "structured"
    assert body1["meal"]["client_channel"] == "api"
    assert body1["daily"]["intake"]["calories_kcal"] == 220.0

    # Idempotency replay returns identical meal id without duplicating
    m1_replay = client.post(
        "/api/v1/meals",
        headers={**headers, "Idempotency-Key": "idem-meal-1"},
        json={
            "eaten_at": "2026-11-27T07:30:00Z",
            "meal_category": "lunch",
            "external_id": "sync-m1",
            "note": "Homemade lunch",
            "items": [
                {
                    "cleaned_food_name": "roti",
                    "portion_text": "2 rotis",
                    "estimated_grams": 80,
                    "calories_kcal": 220,
                    "protein_g": 6,
                    "carbs_g": 40,
                    "fat_g": 4,
                    "fiber_g": 3,
                }
            ],
        },
    )
    assert m1_replay.status_code == 201
    assert m1_replay.json()["meal"]["id"] == body1["meal"]["id"]

    # Idempotency key conflict with different body -> 409
    m1_conflict = client.post(
        "/api/v1/meals",
        headers={**headers, "Idempotency-Key": "idem-meal-1"},
        json={
            "eaten_at": "2026-11-27T07:30:00Z",
            "items": [{"cleaned_food_name": "rice", "calories_kcal": 999}],
        },
    )
    assert m1_conflict.status_code == 409
    assert m1_conflict.json()["error"]["code"] == "idempotency_conflict"

    # Direct nutrients-only entry
    m2 = client.post(
        "/api/v1/meals/nutrients",
        headers=headers,
        json={
            "eaten_at": "2026-11-27T10:00:00Z",
            "meal_category": "snack",
            "label": "Protein shake (label)",
            "calories_kcal": 240,
            "protein_g": 30,
            "carbs_g": 12,
            "fat_g": 5,
            "fiber_g": 2,
            "micronutrients": {"calcium_mg": 150},
        },
    )
    assert m2.status_code == 201
    assert m2.json()["meal"]["entry_source"] == "nutrients_only"
    assert m2.json()["daily"]["intake"]["calories_kcal"] == 460.0
    assert m2.json()["daily"]["remaining"]["protein_g"] == 114.0

    # Patch meal item macros
    item_id = body1["meal"]["items"][0]["id"]
    patched_item = client.patch(
        f"/api/v1/meals/{body1['meal']['id']}/items/{item_id}",
        headers=headers,
        json={"calories_kcal": 250, "protein_g": 8},
    )
    assert patched_item.status_code == 200
    assert patched_item.json()["calories_kcal"] == 250.0

    # Structured exercise outflow
    ex1 = client.post(
        "/api/v1/exercises",
        headers=headers,
        json={
            "performed_at": "2026-11-27T02:00:00Z",
            "activity_type": "cardio",
            "activity_name": "running",
            "duration_minutes": 30,
            "distance_km": 5.0,
            "calories_burned_kcal": 340,
            "external_id": "watch-run-1",
            "notes": "Morning 5k",
        },
    )
    assert ex1.status_code == 201
    assert ex1.json()["calories_burned_kcal"] == 340.0

    # Duplicate external_id rejected with 409
    ex_dup = client.post(
        "/api/v1/exercises",
        headers=headers,
        json={
            "performed_at": "2026-11-27T02:00:00Z",
            "activity_type": "cardio",
            "activity_name": "running",
            "calories_burned_kcal": 340,
            "external_id": "watch-run-1",
        },
    )
    assert ex_dup.status_code == 409

    # Daily summary reflects updated meal item + exercise net balance
    daily = client.get("/api/v1/meals/daily-summary?date=2026-11-27", headers=headers)
    assert daily.status_code == 200
    djson = daily.json()
    assert djson["intake"]["calories_kcal"] == 490.0
    assert djson["outflow"]["calories_burned_kcal"] == 340.0
    assert djson["net_calories_kcal"] == 150.0

    # Search q filter
    search_meals = client.get("/api/v1/meals?q=shake", headers=headers)
    assert search_meals.status_code == 200
    assert search_meals.json()["total"] == 1
