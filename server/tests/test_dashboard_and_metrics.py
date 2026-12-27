from __future__ import annotations

from tests.conftest import auth_headers, register_user


def test_dashboard_ranges_timezone_and_body_metrics_habits(client):
    # Asia/Kolkata is UTC+05:30 -> 2026-11-10T19:00:00Z is 2026-11-11 00:30 IST!
    user = register_user(client, "dash@example.com", "StrongPass123!", timezone="Asia/Kolkata")
    headers = auth_headers(user["access_token"])

    client.post(
        "/api/v1/meals/nutrients",
        headers=headers,
        json={"eaten_at": "2026-11-10T19:00:00Z", "meal_category": "dinner", "calories_kcal": 600, "protein_g": 40},
    )
    client.post(
        "/api/v1/exercises",
        headers=headers,
        json={
            "performed_at": "2026-11-11T02:00:00Z",
            "activity_type": "strength",
            "activity_name": "weight_training",
            "duration_minutes": 45,
            "calories_burned_kcal": 250,
        },
    )

    bm1 = client.post(
        "/api/v1/body-metrics",
        headers=headers,
        json={"weight_kg": 72.5, "recorded_at": "2026-11-10T01:00:00Z", "sync_profile_weight": True},
    )
    assert bm1.status_code == 201
    bm2 = client.post(
        "/api/v1/body-metrics",
        headers=headers,
        json={"weight_kg": 71.8, "recorded_at": "2026-11-11T01:00:00Z", "sync_profile_weight": True},
    )
    assert bm2.status_code == 201
    assert client.get("/api/v1/profile", headers=headers).json()["current_weight_kg"] == 71.8

    h1 = client.post(
        "/api/v1/habits",
        headers=headers,
        json={"habit_key": "water_ml", "value": 2500, "unit": "ml", "logged_at": "2026-11-11T08:00:00Z"},
    )
    assert h1.status_code == 201
    assert client.get("/api/v1/habits?habit_key=water_ml", headers=headers).json()["total"] == 1

    # Query exact range 2026-11-10..2026-11-11 in IST
    dash = client.get("/api/v1/dashboard?start_date=2026-11-10&end_date=2026-11-11&granularity=day", headers=headers)
    assert dash.status_code == 200
    d = dash.json()
    assert d["period"]["timezone"] == "Asia/Kolkata"
    assert d["summary"]["totals"]["intake_calories_kcal"] == 600.0
    assert d["summary"]["totals"]["outflow_calories_kcal"] == 250.0
    assert d["summary"]["totals"]["net_calories_kcal"] == 350.0
    # 2026-11-10T19:00Z belongs to 2026-11-11 bucket in Asia/Kolkata
    assert d["series"][0]["label"] == "2026-11-10"
    assert d["series"][0]["intake"]["calories_kcal"] == 0.0
    assert d["series"][1]["label"] == "2026-11-11"
    assert d["series"][1]["intake"]["calories_kcal"] == 600.0
    assert d["series"][1]["outflow"]["calories_burned_kcal"] == 250.0
    assert d["series"][1]["net_calories_kcal"] == 350.0
    assert d["body_metrics"]["latest_weight_kg"] == 71.8
    assert d["body_metrics"]["weight_delta_kg"] == -0.7

    # Month & year shortcuts and invalid mix check
    assert client.get("/api/v1/dashboard?month=2026-11", headers=headers).status_code == 200
    yr = client.get("/api/v1/dashboard?year=2026&include=summary", headers=headers)
    assert yr.status_code == 200
    assert yr.json()["period"]["granularity"] == "month"
    assert yr.json()["series"] is None
    assert client.get("/api/v1/dashboard?year=2026&month=2026-11", headers=headers).status_code == 422
