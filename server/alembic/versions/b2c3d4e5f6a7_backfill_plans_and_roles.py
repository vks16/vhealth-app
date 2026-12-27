"""backfill_plans_and_roles

Revision ID: b2c3d4e5f6a7
Revises: a1b2c3d4e5f6
Create Date: 2026-11-29 20:00:00.000000

"""
from __future__ import annotations

import json
from datetime import datetime, timezone

from alembic import op
import sqlalchemy as sa

revision = "b2c3d4e5f6a7"
down_revision = "a1b2c3d4e5f6"
branch_labels = None
depends_on = None

# Sample prices and limits.
PLANS = [
    {
        "code": "free",
        "name": "Free",
        "monthly_inr": 0, "monthly_usd": 0,
        "annual_inr": 0, "annual_usd": 0,
        "trial_days": 0,
        "limits": {"logs": 200, "storage_mb": 25, "rest_per_day": 2000, "mcp_per_month": 1500, "llm_parses": 0},
        "features": {"structured_meals": True, "structured_exercises": True, "dashboard": True, "mcp": True, "nl_parsing": False, "ai_plans": False, "white_label": False},
    },
    {
        "code": "capacity",
        "name": "Capacity",
        "monthly_inr": 100, "monthly_usd": 200,
        "annual_inr": 1000, "annual_usd": 2000,
        "trial_days": 14,
        "limits": {"logs": 2000, "storage_mb": 500, "rest_per_day": 5000, "mcp_per_month": 5000, "llm_parses": 0},
        "features": {"structured_meals": True, "structured_exercises": True, "dashboard": True, "mcp": True, "nl_parsing": False, "ai_plans": False, "white_label": False},
    },
    {
        "code": "premium",
        "name": "Premium",
        "monthly_inr": 500, "monthly_usd": 1000,
        "annual_inr": 5000, "annual_usd": 10000,
        "trial_days": 14,
        "limits": {"logs": 10000, "storage_mb": 2000, "rest_per_day": 10000, "mcp_per_month": 10000, "llm_parses": 1000},
        "features": {"structured_meals": True, "structured_exercises": True, "dashboard": True, "mcp": True, "nl_parsing": True, "ai_plans": True, "white_label": True},
    },
]

now = datetime.now(timezone.utc).isoformat()


def upgrade() -> None:
    conn = op.get_bind()

    for p in PLANS:
        # Plan
        conn.execute(sa.text(
            "INSERT INTO plans (code, name, audience, status, created_at, updated_at) "
            "VALUES (:code, :name, 'personal', 'active', :now, :now)"
        ), {"code": p["code"], "name": p["name"], "now": now})

        plan_id = conn.execute(
            sa.text("SELECT id FROM plans WHERE code = :code"), {"code": p["code"]}
        ).scalar_one()

        # PlanVersion
        conn.execute(sa.text(
            "INSERT INTO plan_versions (plan_id, version, status, limits_json, features_json, trial_days, published_at, created_at) "
            "VALUES (:plan_id, 1, 'published', :limits, :features, :trial_days, :now, :now)"
        ), {
            "plan_id": plan_id,
            "limits": json.dumps(p["limits"]),
            "features": json.dumps(p["features"]),
            "trial_days": p["trial_days"],
            "now": now,
        })

        pv_id = conn.execute(
            sa.text("SELECT id FROM plan_versions WHERE plan_id = :pid AND version = 1"), {"pid": plan_id}
        ).scalar_one()

        # Link plan to its current version
        conn.execute(sa.text(
            "UPDATE plans SET current_version_id = :pv_id WHERE id = :pid"
        ), {"pv_id": pv_id, "pid": plan_id})

        # PlanPrices (4 per plan: INR monthly, INR annual, USD monthly, USD annual)
        for currency, interval, amount in [
            ("inr", "month", p["monthly_inr"]),
            ("inr", "year", p["annual_inr"]),
            ("usd", "month", p["monthly_usd"]),
            ("usd", "year", p["annual_usd"]),
        ]:
            conn.execute(sa.text(
                "INSERT INTO plan_prices (plan_version_id, provider, currency, interval, unit_amount, active, created_at) "
                "VALUES (:pv_id, 'manual', :currency, :interval, :amount, :active, :now)"
            ), {"pv_id": pv_id, "currency": currency, "interval": interval, "amount": amount, "active": True, "now": now})

    # Grant platform_owner to is_admin users (bound bool: Postgres rejects boolean = integer)
    conn.execute(sa.text(
        "INSERT INTO user_roles (user_id, role, created_at) "
        "SELECT id, 'platform_owner', :now FROM users WHERE is_admin = :is_admin"
    ), {"now": now, "is_admin": True})

    # Set email_verified_at for existing users who don't have it
    conn.execute(sa.text(
        "UPDATE users SET email_verified_at = created_at WHERE email_verified_at IS NULL"
    ))

    # Create billing accounts and subscriptions for existing users
    # First get the free plan's version and price IDs for default
    free_pv_id = conn.execute(sa.text(
        "SELECT pv.id FROM plan_versions pv JOIN plans p ON p.id = pv.plan_id "
        "WHERE p.code = 'free' AND pv.version = 1"
    )).scalar_one()
    free_price_id = conn.execute(sa.text(
        "SELECT id FROM plan_prices WHERE plan_version_id = :pv_id AND currency = 'usd' AND interval = 'month'"
    ), {"pv_id": free_pv_id}).scalar_one()

    users = conn.execute(sa.text("SELECT id, plan_tier FROM users")).fetchall()
    for user_id, tier in users:
        # Billing account
        conn.execute(sa.text(
            "INSERT INTO billing_accounts (owner_type, owner_id, provider, currency, address_json, status, created_at, updated_at) "
            "VALUES ('user', :uid, 'manual', 'usd', '{}', 'active', :now, :now)"
        ), {"uid": user_id, "now": now})
        ba_id = conn.execute(sa.text(
            "SELECT id FROM billing_accounts WHERE owner_type = 'user' AND owner_id = :uid"
        ), {"uid": user_id}).scalar_one()

        # Look up the right plan version + price
        pv_id = conn.execute(sa.text(
            "SELECT pv.id FROM plan_versions pv JOIN plans p ON p.id = pv.plan_id "
            "WHERE p.code = :tier AND pv.version = 1"
        ), {"tier": tier}).scalar_one_or_none() or free_pv_id

        price_id = conn.execute(sa.text(
            "SELECT id FROM plan_prices WHERE plan_version_id = :pv_id AND currency = 'usd' AND interval = 'month'"
        ), {"pv_id": pv_id}).scalar_one_or_none() or free_price_id

        conn.execute(sa.text(
            "INSERT INTO subscriptions (owner_type, owner_id, plan_version_id, plan_price_id, "
            "billing_account_id, provider, status, currency, interval, unit_amount, quantity, "
            "trial_days_snapshot, cancel_at_period_end, metadata_json, created_at, updated_at) "
            "VALUES ('user', :uid, :pv_id, :price_id, :ba_id, 'manual', 'active', 'usd', 'month', 0, 1, 0, :cancel, '{}', :now, :now)"
        ), {"uid": user_id, "pv_id": pv_id, "price_id": price_id, "ba_id": ba_id, "cancel": False, "now": now})


def downgrade() -> None:
    conn = op.get_bind()
    # Remove subscriptions and billing accounts created by this migration
    conn.execute(sa.text("DELETE FROM subscriptions WHERE provider = 'manual'"))
    conn.execute(sa.text("DELETE FROM billing_accounts WHERE provider = 'manual'"))
    # Remove platform_owner roles
    conn.execute(sa.text("DELETE FROM user_roles WHERE role = 'platform_owner'"))
    # Remove seeded plans (cascade deletes versions and prices)
    conn.execute(sa.text("UPDATE plans SET current_version_id = NULL WHERE code IN ('free', 'capacity', 'premium')"))
    conn.execute(sa.text("DELETE FROM plan_prices WHERE plan_version_id IN (SELECT id FROM plan_versions WHERE plan_id IN (SELECT id FROM plans WHERE code IN ('free', 'capacity', 'premium')))"))
    conn.execute(sa.text("DELETE FROM plan_versions WHERE plan_id IN (SELECT id FROM plans WHERE code IN ('free', 'capacity', 'premium'))"))
    conn.execute(sa.text("DELETE FROM plans WHERE code IN ('free', 'capacity', 'premium')"))
    # Reset email_verified_at (can't perfectly reverse, so leave it)
