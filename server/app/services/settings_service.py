"""Platform settings stored in the database (edited in the admin site), cached for 30 seconds per process."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from sqlalchemy.orm import Session

from app.models.system import PlatformSetting, PlatformSettingVersion


_cache: dict[str, tuple[Any, datetime]] = {}
_MISSING = object()  # cached "no such setting"
CACHE_TTL_SECONDS = 30


def _is_cache_valid(key: str) -> bool:
    """Whether the cached value for a key is younger than CACHE_TTL_SECONDS."""
    if key not in _cache:
        return False
    _, ts = _cache[key]
    age = (datetime.now(timezone.utc) - ts).total_seconds()
    return age < CACHE_TTL_SECONDS


def get_setting(platform_db: Session, key: str, default: Any = None) -> Any:
    """A setting's value (cached, including "not set"), or ``default``."""
    if _is_cache_valid(key):
        value = _cache[key][0]
        return default if value is _MISSING else value
    row = platform_db.query(PlatformSetting).filter(PlatformSetting.key == key).first()
    value = row.value_json if row is not None else _MISSING
    _cache[key] = (value, datetime.now(timezone.utc))
    return default if value is _MISSING else value


def get_int(platform_db: Session, key: str, default: int = 0) -> int:
    """A setting as an int (``{"value": n}`` values unwrapped)."""
    v = get_setting(platform_db, key, default)
    if isinstance(v, dict):
        return int(v.get("value", default))
    return int(v) if v is not None else default


def get_bool(platform_db: Session, key: str, default: bool = False) -> bool:
    """A setting as a bool (``{"value": b}`` values unwrapped; "true"/"1" strings count)."""
    v = get_setting(platform_db, key, default)
    if isinstance(v, dict):
        return bool(v.get("value", default))
    return bool(v) if v is not None else default


def get_str(platform_db: Session, key: str, default: str = "") -> str:
    """A setting as a string (``{"value": s}`` values unwrapped)."""
    v = get_setting(platform_db, key, default)
    if isinstance(v, dict):
        return str(v.get("value", default))
    return str(v) if v is not None else default


def set_setting(
    platform_db: Session,
    key: str,
    value: Any,
    value_type: str = "string",
    category: str = "general",
    description: str | None = None,
    is_public: bool = False,
    is_secret: bool = False,
    changed_by: int | None = None,
    reason: str | None = None,
) -> PlatformSetting:
    """Create or update a setting, keep the previous value as a version, and clear its cache entry. Commits."""
    row = platform_db.query(PlatformSetting).filter(PlatformSetting.key == key).first()
    old_value = row.value_json if row else None
    if row is None:
        row = PlatformSetting(
            key=key,
            value_json=value if not isinstance(value, dict) else value,
            value_type=value_type,
            category=category,
            description=description,
            is_public=is_public,
            is_secret=is_secret,
            updated_by=changed_by,
            version=1,
        )
        platform_db.add(row)
    else:
        row.value_json = value if not isinstance(value, dict) else value
        row.value_type = value_type
        row.category = category
        if description is not None:
            row.description = description
        row.is_public = is_public
        row.is_secret = is_secret
        row.updated_by = changed_by
        row.version = (row.version or 1) + 1
    # Version history
    platform_db.add(PlatformSettingVersion(
        key=key,
        old_value_json=old_value,
        new_value_json=row.value_json,
        changed_by=changed_by,
        reason=reason,
    ))
    platform_db.commit()
    platform_db.refresh(row)
    # Invalidate cache
    _cache.pop(key, None)
    return row


def invalidate_cache(key: str | None = None) -> None:
    """Drop one cached setting, or all of them."""
    if key:
        _cache.pop(key, None)
    else:
        _cache.clear()