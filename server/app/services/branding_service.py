"""White-labelled hosted pages: an organization's name, logo and colour on the sign-in, sign-up and
consent pages its apps send people to, when its plan has the ``white_label`` feature."""
from __future__ import annotations

import re
from typing import Any
from urllib.parse import parse_qs, urlsplit

from sqlalchemy.orm import Session

from app.models.oauth import DeveloperApp
from app.models.organization import Organization
from app.services import entitlements_service

COLOR = re.compile(r"^#[0-9a-fA-F]{6}$")


def allowed(platform_db: Session, org_id: int) -> bool:
    """Whether the organization's plan includes white-labelled pages."""
    features = entitlements_service.resolve_entitlements(platform_db, "organization", org_id).features or {}
    return bool(features.get("white_label"))


def org_brand(platform_db: Session, org: Organization | None) -> dict[str, Any] | None:
    """What the hosted pages show for the organization: ``{name, logo_url, color}``, or None for the plain Vhealth
    look (nothing set, deleted, or the plan doesn't include it). Values are checked again here because they end up
    in a style attribute and an image URL."""
    if org is None or org.deleted_at is not None:
        return None
    if not (org.brand_display_name or org.brand_logo_url or org.brand_primary_color):
        return None
    if not allowed(platform_db, org.id):
        return None
    logo = org.brand_logo_url if (org.brand_logo_url or "").startswith("https://") else None
    color = org.brand_primary_color if COLOR.match(org.brand_primary_color or "") else None
    return {"name": org.brand_display_name or org.name, "logo_url": logo, "color": color,
            "on_color": on_color(color) if color else None}


def on_color(hex_color: str) -> str:
    """Black or white, whichever reads better on the colour (WCAG relative luminance)."""
    def channel(i: int) -> float:
        c = int(hex_color[i:i + 2], 16) / 255
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
    lum = 0.2126 * channel(1) + 0.7152 * channel(3) + 0.0722 * channel(5)
    return "#000000" if (lum + 0.05) / 0.05 > 1.05 / (lum + 0.05) else "#ffffff"


def brand_for_next(platform_db: Session, next_path: str | None) -> dict[str, Any] | None:
    """The brand for a sign-in or sign-up page that continues to an app's authorization (``next`` is
    ``/api/v1/oauth/authorize?client_id=…``); None otherwise."""
    parts = urlsplit(next_path or "")
    if parts.path != "/api/v1/oauth/authorize":
        return None
    client_id = (parse_qs(parts.query).get("client_id") or [""])[0]
    app = platform_db.query(DeveloperApp).filter(DeveloperApp.client_id == client_id).first() if client_id else None
    if app is None or app.status != "active":
        return None
    return org_brand(platform_db, platform_db.get(Organization, app.org_id))
