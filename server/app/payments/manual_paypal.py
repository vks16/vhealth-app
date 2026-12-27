"""PayPal paid to our business account through a PayPal.Me link (manual: an admin approves).

PayPal.Me links accept the amount in the URL (``https://paypal.me/name/29.00USD``), so the customer
only confirms. They then report the PayPal transaction ID with "I have paid".
"""
from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any, Mapping

from app.core.errors import VhealthError
from app.payments.base import PaymentProvider, SettingField
from app.payments.manual_upi import major_units

if TYPE_CHECKING:
    from app.models.billing import Order

PAYPAL_RE = re.compile(r"^https://(www\.)?(paypal\.me|paypal\.com/paypalme)/[A-Za-z0-9_.-]{1,64}$")


class PayPalManual(PaymentProvider):
    """PayPal to the business's PayPal.Me link, for USD orders (customers outside India)."""

    key = "paypal"
    label = "PayPal"
    kind = "manual"
    currencies = ("usd",)
    reference_label = "PayPal transaction ID"
    settings_fields = (
        SettingField("link", "PayPal.Me link", hint="Customers open it with the amount filled in.",
                     placeholder="https://paypal.me/yourname"),
    )

    def validate_settings(self, values: Mapping[str, Any]) -> dict[str, str]:
        """Accept only a PayPal.Me link, so customers are never sent anywhere else. Blank turns PayPal off."""
        link = str(values.get("link") or "").strip().rstrip("/")
        if link and not PAYPAL_RE.match(link):
            raise VhealthError(422, "invalid_paypal", "Use your PayPal.Me link, like https://paypal.me/yourname")
        return {"link": link}

    def pay_options(self, order: "Order", settings: Mapping[str, Any]) -> dict[str, Any]:
        """The PayPal.Me link with the order's amount and currency appended."""
        return {
            "instructions": "Pay with PayPal. The amount is filled in for you.",
            "link": {"url": f"{settings['link']}/{major_units(order.amount)}{order.currency.upper()}",
                     "label": "Pay on PayPal", "mobile_only": False},
        }
