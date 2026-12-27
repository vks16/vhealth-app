from __future__ import annotations

import pytest


def _signup_and_login(client, email="meter@example.com"):
    client.post("/api/v1/account/signup", json={
        "email": email,
        "password": "StrongPass123!",
        "full_name": "Meter User",
    })
    resp = client.post("/api/v1/account/login", json={
        "email": email,
        "password": "StrongPass123!",
    })
    return resp.json()["access_token"]


def test_usage_counter_increment(client):
    from app.services.metering_service import increment_counter, get_counter
    from app.db.session import get_platform_session_factory
    from app.models.platform import User
    db = get_platform_session_factory()()
    try:
        # Create a user first
        user = User(email="meter@test.com", password_hash="hash", full_name="Meter", is_active=True)
        db.add(user)
        db.commit()
        db.refresh(user)
        increment_counter(db, org_id=None, app_id=None, user_id=user.id, meter="api_request", amount=5)
        val = get_counter(db, org_id=None, app_id=None, user_id=user.id, meter="api_request")
        assert val == 5
    finally:
        db.close()


def test_mau_recording(client):
    from app.services.metering_service import record_mau, count_mau
    from app.db.session import get_platform_session_factory
    from app.models.platform import User
    from app.models.organization import Organization
    db = get_platform_session_factory()()
    try:
        user = User(email="mau@test.com", password_hash="hash", full_name="MAU", is_active=True)
        db.add(user)
        db.commit()
        db.refresh(user)
        org = Organization(name="Test", slug="test", billing_country="IN", created_by=user.id)
        db.add(org)
        db.commit()
        db.refresh(org)
        assert record_mau(db, org.id, None, user.id) is True
        assert record_mau(db, org.id, None, user.id) is False  # duplicate
        assert count_mau(db, org.id) == 1
    finally:
        db.close()


def test_entitlements_legacy_fallback(client):
    from app.services.entitlements_service import resolve_entitlements
    from app.db.session import get_platform_session_factory
    db = get_platform_session_factory()()
    try:
        ent = resolve_entitlements(db, "user", 999)
        assert ent.plan_code == "free"
        assert ent.limits.get("ai_credits_month", -1) == 0
    finally:
        db.close()