"""Razorpay payment links (hosted: Razorpay confirms by webhook and the order is marked paid).

Each order gets a one-time payment link for its exact amount, so any coupon works without creating
anything in Razorpay. Installed but off until ``razorpay`` is listed in ``PAYMENT_PROVIDERS`` and
``RAZORPAY_KEY_ID``, ``RAZORPAY_KEY_SECRET`` and ``RAZORPAY_WEBHOOK_SECRET`` are set.
In the Razorpay dashboard, the webhook must send the ``payment_link.paid`` event to
``/api/v1/billing/webhooks/razorpay``.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import uuid
from typing import TYPE_CHECKING, Any, Mapping

from app.core.config import get_settings
from app.core.errors import VhealthError
from app.payments.base import HostedPayment, PaymentProvider, ProviderPayment

if TYPE_CHECKING:
    from app.models.billing import Order


class Razorpay(PaymentProvider):
    """Razorpay one-time payment links (card, UPI, netbanking, wallets), for INR orders."""

    key = "razorpay"
    label = "Razorpay"
    kind = "hosted"
    currencies = ("inr",)
    env_note = "Keys come from RAZORPAY_KEY_ID, RAZORPAY_KEY_SECRET and RAZORPAY_WEBHOOK_SECRET in .env."

    def is_ready(self, settings: Mapping[str, Any]) -> bool:
        """Ready when the API keys are in ``.env`` (Razorpay has no admin-editable settings)."""
        s = get_settings()
        return bool(s.razorpay_key_id and s.razorpay_key_secret)

    def _client(self):
        """An authenticated Razorpay SDK client (imported lazily so the app starts without it)."""
        import razorpay

        s = get_settings()
        return razorpay.Client(auth=(s.razorpay_key_id, s.razorpay_key_secret))

    def pay_options(self, order: "Order", settings: Mapping[str, Any]) -> dict[str, Any]:
        """Just a sentence: the console shows a "Pay" button that calls :meth:`start_payment`."""
        return {"instructions": "Pay by card, UPI, netbanking or wallet on Razorpay. You'll come back here when it's done."}

    def start_payment(self, order: "Order", settings: Mapping[str, Any], return_url: str,
                      buyer_email: str | None) -> HostedPayment:
        """Create a payment link for exactly ``order.amount``, carrying ``order_id`` in its notes."""
        data: dict[str, Any] = {
            "amount": order.amount, "currency": order.currency.upper(),
            "description": f"VHealth {order.snapshot_json['plan']['name']} ({order.interval}), order #{order.id}"[:2048],
            # reference_id must be unique per link, and a customer may open the payment page more than once.
            "reference_id": f"order-{order.id}-{uuid.uuid4().hex[:6]}",
            "callback_url": return_url, "callback_method": "get",
            "notes": {"order_id": str(order.id)}, "reminder_enable": False,
        }
        if buyer_email:
            data["customer"] = {"email": buyer_email}
        link = self._client().payment_link.create(data)
        return HostedPayment(url=link["short_url"], reference={"payment_link_id": link["id"]})

    def parse_webhook(self, body: bytes, headers: Mapping[str, str]) -> ProviderPayment | None:
        """Check ``X-Razorpay-Signature`` (HMAC-SHA256 of the body) and read ``payment_link.paid``."""
        secret = get_settings().razorpay_webhook_secret
        if not secret:
            raise VhealthError(503, "webhook_not_configured", "Razorpay webhook secret is not configured")
        expected = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expected, headers.get("x-razorpay-signature", "")):
            raise VhealthError(400, "invalid_signature", "Invalid signature")
        event = json.loads(body)
        if event.get("event") != "payment_link.paid":
            return None
        link = event.get("payload", {}).get("payment_link", {}).get("entity", {})
        payment_id = event.get("payload", {}).get("payment", {}).get("entity", {}).get("id")
        return ProviderPayment(
            # Razorpay sends a unique id per delivery; fall back to a hash of the body.
            event_id=headers.get("x-razorpay-event-id") or hashlib.sha256(body).hexdigest(),
            event_type="payment_link.paid",
            order_id=(link.get("notes") or {}).get("order_id"),
            currency=(link.get("currency") or "").lower(),
            amount_paid=int(link.get("amount_paid") or 0),
            reference={"payment_link_id": link.get("id"), "payment_id": payment_id},
        )
