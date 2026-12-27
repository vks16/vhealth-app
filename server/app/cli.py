"""Operator commands. Run inside the backend container:

    docker compose exec backend python -m app.cli seed-pricing

seed-pricing creates and publishes the developer plans below (idempotent) and publishes a
pricing snapshot so the web pricing page and the console plan chooser pick them up.
Payments need nothing created at a provider: each order is paid for its exact amount.

    docker compose exec backend python -m app.cli maintenance off
    docker compose exec backend python -m app.cli maintenance on --note "Back at 6 PM IST"

maintenance turns maintenance mode on or off without the console (e.g. if you are locked
out); `maintenance status` prints the current state. `maintenance off` is refused (exit
code 1) while the seller's billing details are incomplete, like the admin toggle.
"""
from __future__ import annotations

import argparse
import sys
from typing import Any

from app.core.errors import VhealthError
from app.db.session import get_platform_session_factory
from app.models.pricing import Plan
from app.services import pricing_service

# Sample figures: set your own in the admin site. "dev_free" because the personal plans own "free".
DEVELOPER_PLANS: list[dict[str, Any]] = [
    {"code": "dev_free", "name": "Free", "trial_days": 0,
     "limits": {"mau": 1000, "api_requests_month": 25000, "mcp_calls_month": 2500, "ai_credits_month": 0,
                "storage_bytes": 1073741824, "apps": 2},
     "features": {"server_ai": False, "white_label": False},
     "prices": {"usd": {"month": 0, "year": 0}, "inr": {"month": 0, "year": 0}}},
    {"code": "launch", "name": "Launch", "trial_days": 14,
     "limits": {"mau": 2000, "api_requests_month": 50000, "mcp_calls_month": 5000, "ai_credits_month": 500,
                "storage_bytes": 2147483648, "apps": 5},
     "features": {"server_ai": True, "white_label": False},
     "prices": {"usd": {"month": 1000, "year": 10000}, "inr": {"month": 100000, "year": 1000000}}},
    {"code": "scale", "name": "Scale", "trial_days": 14,
     "limits": {"mau": 10000, "api_requests_month": 200000, "mcp_calls_month": 20000, "ai_credits_month": 2000,
                "storage_bytes": 10737418240, "apps": None},
     "features": {"server_ai": True, "white_label": True, "own_database": True},
     "prices": {"usd": {"month": 5000, "year": 50000}, "inr": {"month": 500000, "year": 5000000}}},
]


def seed_pricing(db, publish: bool = True) -> list[str]:
    """Create and publish the default developer plans that don't exist yet, then publish pricing.

    Idempotent: existing plans and versions are left alone.

    Args:
        db: a platform database session.
        publish: also create a pricing publication (and ask the website to rebuild).
    Returns:
        One log line per change, printed by the command.
    """
    log: list[str] = []
    for spec in DEVELOPER_PLANS:
        plan = db.query(Plan).filter(Plan.code == spec["code"]).first()
        if plan is None:
            plan = pricing_service.create_plan(db, spec["code"], spec["name"], "developer")
            log.append(f"created plan {spec['code']}")
        if plan.current_version_id is None:
            pv = pricing_service.create_plan_version(db, plan.id, spec["limits"], spec["features"], spec["trial_days"])
            for currency, by_interval in spec["prices"].items():
                for interval, amount in by_interval.items():
                    pricing_service.add_plan_price(db, pv.id, "manual", currency, interval, amount)
            pricing_service.publish_plan_version(db, pv.id)
            log.append(f"published {spec['code']} v{pv.version}")

    if publish:
        pub = pricing_service.create_pricing_publication(db, notes="seed-pricing")
        try:
            pricing_service.dispatch_pricing_published(pub)
        except Exception as exc:  # best effort (web rebuild trigger)
            log.append(f"web rebuild dispatch skipped: {exc}")
        log.append(f"pricing publication {pub.id}")
    return log


def maintenance_command(db: Any, action: str, note: str | None = None) -> list[str]:
    """Turn maintenance mode on or off (audited), or report it; returns lines to print.

    Args:
        action: "on", "off" or "status". note: optional message shown to users while it's on.
    """
    from app.services import audit_service, maintenance_service

    if action != "status":
        before = maintenance_service.read_state(db)
        state = maintenance_service.set_state(db, action == "on", note, actor_id=None)
        if state.enabled != before.enabled:
            audit_service.record(
                db, "system", None, "maintenance_enabled" if state.enabled else "maintenance_disabled",
                target_type="platform_setting",
                before={"enabled": before.enabled, "note": before.note},
                after={"enabled": state.enabled, "note": state.note},
            )
    state = maintenance_service.read_state(db)
    if not state.enabled:
        return ["maintenance: off"]
    lines = [f"maintenance: on since {state.since or 'unknown'}"]
    if state.note:
        lines.append(f"note: {state.note}")
    lines.append(f"running API processes follow within {maintenance_service.CACHE_TTL_SECONDS}s")
    return lines


def main(argv: list[str] | None = None) -> int:
    """Parse ``python -m app.cli <command>`` arguments and run the command; returns the process exit code."""
    parser = argparse.ArgumentParser(prog="python -m app.cli")
    commands = parser.add_subparsers(dest="command", required=True)
    seed = commands.add_parser("seed-pricing", help="create + publish the developer plans")
    seed.add_argument("--no-publish", action="store_true", help="skip the pricing publication")
    maint = commands.add_parser("maintenance", help="turn maintenance mode on or off, or show it")
    maint.add_argument("action", choices=["on", "off", "status"])
    maint.add_argument("--note", default=None, help="optional note shown on the maintenance page")
    args = parser.parse_args(argv)

    db = get_platform_session_factory()()
    try:
        if args.command == "maintenance":
            try:
                lines = maintenance_command(db, args.action, args.note)
            except VhealthError as exc:  # e.g. billing details missing when switching off
                print(f"refused: {exc.message}", file=sys.stderr)
                return 1
            for line in lines:
                print(line)
        else:
            for line in seed_pricing(db, publish=not args.no_publish):
                print(line)
    finally:
        db.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
