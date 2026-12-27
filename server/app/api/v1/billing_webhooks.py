"""Webhooks from hosted payment methods: ``POST /api/v1/billing/webhooks/{provider}``.

One route for every hosted method in ``app/payments``. The provider plugin checks the signature and
reads the payment; each delivery is stored in ``billing_events`` and processed once (a repeat
delivery with the same event id is acknowledged and skipped, a failed one is retried by the provider).
"""
from __future__ import annotations

import json

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy.orm import Session

from app.api.deps import get_platform_db
from app.core.errors import VhealthError
from app.payments import registry
from app.services import billing_service, order_service

router = APIRouter(prefix="/billing", tags=["billing-webhooks"])


@router.post("/webhooks/{provider_key}")
async def provider_webhook(provider_key: str, request: Request, platform_db: Session = Depends(get_platform_db)):
    """Receive a hosted provider's webhook and mark the order it pays as paid.

    Accepted even when the method has since been switched off, so payments already started still land.

    Returns:
        200 when the event is processed or ignored; 400 bad signature; 404 unknown or non-hosted
        provider; 503 webhook secret missing.
    """
    provider = registry.get(provider_key)
    if provider is None or provider.kind != "hosted":
        raise VhealthError(404, "not_found", "Unknown payment provider")
    body = await request.body()
    payment = provider.parse_webhook(body, request.headers)
    if payment is None:  # an event we don't use; acknowledge so the provider stops retrying
        return Response(status_code=200)

    def process(db: Session, _payload: dict) -> None:
        """Apply the verified payment to its order (run once per event id)."""
        order_service.provider_paid(db, payment.order_id, provider.key, payment.currency, payment.amount_paid,
                                    payment.reference)

    billing_service.handle_webhook_event(platform_db, provider.key, payment.event_id, payment.event_type,
                                         json.loads(body), processor=process)
    return Response(status_code=200)
