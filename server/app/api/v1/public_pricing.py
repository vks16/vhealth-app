"""Public pricing (/api/v1/public/pricing): the latest published plans for the website and console, cached."""
from __future__ import annotations

import hashlib
import json

from fastapi import APIRouter, Depends, Response
from sqlalchemy.orm import Session

from app.api.deps import get_platform_db
from app.models.pricing import PricingPublication
from app.services import pricing_service

router = APIRouter(prefix="/public", tags=["public"])


@router.get("/pricing")
def get_public_pricing(
    platform_db: Session = Depends(get_platform_db),
):
    """The latest pricing publication plus the live GST rate (empty plans before the first publication)."""
    pub = platform_db.query(PricingPublication).filter(
        PricingPublication.status == "published"
    ).order_by(PricingPublication.published_at.desc()).first()

    if pub is None:
        # No published pricing yet; return empty
        snapshot = {"schema_version": 1, "publication_id": None, "published_at": None, "plans": [],
                    "gst_rate_percent": pricing_service.gst_rate_percent()}
        content = json.dumps(snapshot)
        return Response(
            content=content,
            media_type="application/json",
            headers={"ETag": f'"{hashlib.sha256(content.encode()).hexdigest()}"', "Cache-Control": "public, max-age=300"},
        )

    rate = pricing_service.gst_rate_percent()
    content = json.dumps({**pub.snapshot_json, "publication_id": pub.id, "gst_rate_percent": rate})
    etag = f'"{pub.hash}-{rate}"'
    return Response(
        content=content,
        media_type="application/json",
        headers={"ETag": etag, "Cache-Control": "public, max-age=300, s-maxage=3600, stale-while-revalidate=86400"},
    )


@router.get("/pricing/{publication_id}")
def get_pricing_by_publication(
    publication_id: int,
    platform_db: Session = Depends(get_platform_db),
):
    """A specific pricing publication by id."""
    pub = platform_db.query(PricingPublication).filter(
        PricingPublication.id == publication_id
    ).first()
    if pub is None:
        return Response(status_code=404, content='{"error":"not_found"}', media_type="application/json")
    rate = pricing_service.gst_rate_percent()
    content = json.dumps({**pub.snapshot_json, "publication_id": pub.id, "gst_rate_percent": rate})
    return Response(
        content=content,
        media_type="application/json",
        headers={"ETag": f'"{pub.hash}-{rate}"', "Cache-Control": "public, max-age=300, s-maxage=3600"},
    )