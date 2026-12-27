"""Maintenance mode: one switch that closes the API and console to everyone except admins.

The state is the `maintenance.enabled` platform setting:
    {"value": true, "note": "Back at 6 PM IST", "since": "<ISO time>", "updated_by": <user id>}

Every request reads it (app/api/maintenance_gate.py), so it is cached per process for
CACHE_TTL_SECONDS. The process that handles the switch drops its cache at once; other
API processes follow within the TTL.
"""
from __future__ import annotations

import time
from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy.orm import Session

from app.core.errors import VhealthError
from app.db.session import get_platform_session_factory
from app.models.platform import User
from app.models.system import PlatformSetting
from app.services import settings_service

SETTING_KEY = "maintenance.enabled"
NOTE_MAX_LENGTH = 200
CACHE_TTL_SECONDS = 10


@dataclass(frozen=True)
class MaintenanceState:
    """Whether maintenance mode is on, its note, since when and who turned it on."""
    enabled: bool = False
    note: str | None = None
    since: str | None = None
    updated_by: int | None = None


OFF = MaintenanceState()
_cached: tuple[float, MaintenanceState] | None = None


def _clean_note(note: object) -> str | None:
    """Trim a note to the allowed length; empty becomes None."""
    if not isinstance(note, str):
        return None
    note = " ".join(note.split())[:NOTE_MAX_LENGTH]
    return note or None


def _parse(raw: object) -> MaintenanceState:
    """Read the stored setting into a MaintenanceState, tolerating older value shapes."""
    # Tolerates values written through the generic settings API (a bare bool, {"value": ...}).
    if isinstance(raw, dict):
        if not raw.get("value"):
            return OFF
        by = raw.get("updated_by")
        return MaintenanceState(
            enabled=True,
            note=_clean_note(raw.get("note")),
            since=raw.get("since") if isinstance(raw.get("since"), str) else None,
            updated_by=by if isinstance(by, int) else None,
        )
    return MaintenanceState(enabled=True) if raw is True else OFF


def read_state(platform_db: Session) -> MaintenanceState:
    """Uncached read from the database."""
    row = platform_db.query(PlatformSetting).filter(PlatformSetting.key == SETTING_KEY).first()
    return _parse(row.value_json) if row is not None else OFF


def cached_state() -> MaintenanceState | None:
    """The cached state if still fresh (no database access), else None."""
    if _cached is not None and time.monotonic() - _cached[0] < CACHE_TTL_SECONDS:
        return _cached[1]
    return None


def current_state() -> MaintenanceState:
    """Cached read for the request gate; opens a session only when the cache is stale."""
    global _cached
    fresh = cached_state()
    if fresh is not None:
        return fresh
    now = time.monotonic()
    db = get_platform_session_factory()()
    try:
        state = read_state(db)
    finally:
        db.close()
    _cached = (now, state)
    return state


def invalidate_cache() -> None:
    """Forget the cached state so the next read goes to the database."""
    global _cached
    _cached = None


def check_can_go_live(platform_db: Session) -> None:
    """The go-live guardrail: refuse to end maintenance while the seller's billing details are incomplete.

    Invoices can't be issued without them, so the site doesn't open to paying customers
    until they're filled in. Only the on → off switch is checked; switching on, editing the note or a
    site that is already live is never blocked.

    Raises:
        VhealthError(409, "billing_details_missing"): ``details.missing`` lists what to fill in.
    """
    from app.services import billing_details_service
    gaps = billing_details_service.missing(platform_db)
    if gaps:
        raise VhealthError(
            409, "billing_details_missing",
            "Fill in the billing details before switching off maintenance mode: " + ", ".join(gaps)
            + ". Admin → Settings → Billing details.",
            details={"missing": gaps},
        )


def set_state(platform_db: Session, enabled: bool, note: str | None, actor_id: int | None) -> MaintenanceState:
    """Turn maintenance on or off (or change the note), store who did it and when, and clear the cache.

    Raises:
        VhealthError(409, "billing_details_missing"): switching off while billing details are incomplete
        (:func:`check_can_go_live`). The admin toggle and the ``maintenance off`` command both come here.
    """
    previous = read_state(platform_db)
    if previous.enabled and not enabled:
        check_can_go_live(platform_db)
    note = _clean_note(note) if enabled else None
    if enabled and previous.enabled and previous.since:
        since = previous.since  # editing the note keeps the original start time
    elif enabled:
        since = datetime.now(timezone.utc).isoformat()
    else:
        since = None
    settings_service.set_setting(
        platform_db,
        SETTING_KEY,
        {"value": enabled, "note": note, "since": since, "updated_by": actor_id},
        value_type="json",
        category="maintenance",
        description="Maintenance mode: only admins (is_admin) can use the API and console",
        changed_by=actor_id,
    )
    invalidate_cache()
    return read_state(platform_db)


def has_access(user: User | None) -> bool:
    """Who gets through while maintenance is on, and who may flip the switch."""
    return bool(user is not None and user.is_active and user.is_admin)
