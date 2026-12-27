"""Where health data lives: the platform database, or an organization's own database (Scale/Enterprise, set up by
an admin) for data written through that organization's apps. Older personal remote_sql
settings keep working; people can't switch to one themselves any more."""
from __future__ import annotations

from contextlib import contextmanager
from typing import Iterator

from sqlalchemy.orm import Session

from app.core.errors import VhealthError
from app.core.security import (
    decrypt_secret,
    validate_remote_sql_url,
)
from app.db.session import get_byo_session_factory
from app.models.organization import Organization
from app.models.platform import UserStorageSettings
from app.schemas.profile import StorageSettingsOut, StorageSettingsPut


def get_or_create_storage_settings(platform_db: Session, user_id: int) -> UserStorageSettings:
    """The user's storage settings, created as platform storage on first use."""
    settings = (
        platform_db.query(UserStorageSettings)
        .filter(UserStorageSettings.user_id == user_id)
        .first()
    )
    if settings is None:
        settings = UserStorageSettings(user_id=user_id, storage_mode="platform")
        platform_db.add(settings)
        platform_db.commit()
        platform_db.refresh(settings)
    return settings


def storage_settings_out(row: UserStorageSettings) -> StorageSettingsOut:
    """Storage settings as the API returns them (never the database URL)."""
    return StorageSettingsOut(
        storage_mode=row.storage_mode,
        remote_sql_configured=bool(row.remote_database_url_encrypted),
        updated_at=row.updated_at,
    )


def update_storage_settings(
    platform_db: Session, user_id: int, payload: StorageSettingsPut
) -> UserStorageSettings:
    """Switch back to platform storage. Own databases aren't self-serve: an admin sets one up
    for a Scale/Enterprise organization, so asking for remote_sql raises VhealthError(403, "own_database_by_admin").
    """
    if payload.storage_mode == "remote_sql":
        raise VhealthError(403, "own_database_by_admin",
                           "Your own database is set up by Vhealth support for organizations on the Scale or "
                           "Enterprise plan. Contact support to arrange it.")
    row = get_or_create_storage_settings(platform_db, user_id)
    row.storage_mode = "platform"
    platform_db.commit()
    platform_db.refresh(row)
    return row


def check_database(raw_url: str) -> str:
    """A customer database URL that is safe (SSRF checks) and reachable, with the health tables created.

    Returns the normalised URL. Raises VhealthError(422/403) for an unsafe URL and (422, "database_unreachable")
    when it can't connect (the driver's message isn't echoed: it can carry the address).
    """
    validated = validate_remote_sql_url(raw_url)
    try:
        get_byo_session_factory(validated)  # connects and creates the domain tables
    except VhealthError:
        raise
    except Exception:
        raise VhealthError(422, "database_unreachable",
                           "Couldn't connect to that database or create the tables. Check the address, user and "
                           "password, and that it accepts connections from Vhealth's server.") from None
    return validated


def org_database_url(platform_db: Session, org_id: int | None) -> str | None:
    """The encrypted URL of the organization's own database, or None (platform storage)."""
    org = platform_db.get(Organization, org_id) if org_id else None
    return org.database_url_encrypted if org else None


@contextmanager
def open_domain_session(platform_db: Session, user_id: int, org_id: int | None = None) -> Iterator[tuple[Session, str]]:
    """Yield (session, storage_mode) for health data. Calls through an organization's app (``org_id``) use the
    organization's own database when it has one; otherwise the user's storage (platform, or an older personal
    remote_sql setting)."""
    encrypted = org_database_url(platform_db, org_id)
    if encrypted is None:
        settings = get_or_create_storage_settings(platform_db, user_id)
        if settings.storage_mode == "platform":
            yield platform_db, "platform"
            return
        if settings.storage_mode != "remote_sql":
            raise VhealthError(500, "storage_config_error", f"Unsupported storage_mode: {settings.storage_mode}")
        if not settings.remote_database_url_encrypted:
            raise VhealthError(500, "storage_config_error", "remote_sql credentials are missing")
        encrypted = settings.remote_database_url_encrypted
    byo_db = get_byo_session_factory(decrypt_secret(encrypted))()
    try:
        yield byo_db, "remote_sql"
    finally:
        byo_db.close()
