"""Plan limits: one vocabulary for every limit.

Limits are read from the owner's plan (`plan_versions.limits_json`) by
`entitlements_service.resolve_entitlements`, with these defaults for keys a plan doesn't set,
then capped by the platform-wide ceiling (platform setting `limits.ceiling`).
A value of None means unlimited; 0 means not included.
"""
from __future__ import annotations

from typing import Any

MB = 1024 * 1024

# key -> (label, default). Defaults are the free tier, used for keys a plan leaves out.
LIMITS: dict[str, tuple[str, int | None]] = {
    "logs": ("Logs stored (meals + exercises)", 200),
    "storage_bytes": ("Storage", 25 * MB),
    "rest_requests_day": ("API requests per day", 2_000),
    "mcp_calls_month": ("MCP calls per month", 1_500),
    "ai_credits_month": ("AI credits per month", 0),
    "mau": ("Monthly active users", 1_000),
    "api_requests_month": ("API requests per month", 25_000),
    "apps": ("Apps per organization", 2),
}

CEILING_SETTING = "limits.ceiling"

# Plan features (switches in plans.features_json). Only list features the code actually checks.
FEATURES: dict[str, str] = {
    "server_ai": "Server AI (log-text parsing, recommendations, plans)",
    "white_label": "White-labelled sign-in and consent pages",
    "own_database": "Own database for app users' health data (set up by an admin)",
}


def effective_limits(plan_limits: dict[str, Any] | None, ceiling: dict[str, Any] | None) -> dict[str, Any]:
    """Every catalog key filled from the plan (or its default), then capped by the ceiling.

    Keys a plan carries that aren't in the catalog (e.g. "overage") pass through unchanged.
    """
    plan_limits = plan_limits or {}
    out: dict[str, Any] = dict(plan_limits)
    for key, (_, default) in LIMITS.items():
        value = plan_limits[key] if key in plan_limits else default
        cap = (ceiling or {}).get(key)
        if isinstance(cap, int) and (value is None or value > cap):
            value = cap
        out[key] = value
    return out


def exceeds(used: int, limit: int | None) -> bool:
    """True when `used` is over `limit` (None = unlimited)."""
    return limit is not None and used > limit
