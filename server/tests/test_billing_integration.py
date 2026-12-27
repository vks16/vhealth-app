from __future__ import annotations

import pytest


def _signup_and_login(client, email="billingint@example.com"):
    client.post("/api/v1/account/signup", json={
        "email": email,
        "password": "StrongPass123!",
        "full_name": "Billing Int User",
    })
    resp = client.post("/api/v1/account/login", json={
        "email": email,
        "password": "StrongPass123!",
    })
    return resp.json()["access_token"]


def test_expire_trials(client):
    from app.services.billing_integration import expire_trials
    from app.db.session import get_platform_session_factory
    db = get_platform_session_factory()()
    try:
        count = expire_trials(db)
        assert isinstance(count, int)
    finally:
        db.close()


def test_process_grace_periods(client):
    from app.services.billing_integration import process_grace_periods
    from app.db.session import get_platform_session_factory
    db = get_platform_session_factory()()
    try:
        count = process_grace_periods(db)
        assert isinstance(count, int)
    finally:
        db.close()
