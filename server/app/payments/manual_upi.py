"""UPI paid straight to our bank account (manual: the customer reports the UTR, an admin approves).

The order page shows a QR code that opens any UPI app with our UPI ID, payee name, the exact amount
and the order number filled in, plus the UPI ID to copy and, on phones, an "Open in a UPI app" link.
"""
from __future__ import annotations

import base64
import io
import re
from typing import TYPE_CHECKING, Any, Mapping
from urllib.parse import quote, urlencode

from app.core.errors import VhealthError
from app.payments.base import PaymentProvider, SettingField

if TYPE_CHECKING:
    from app.models.billing import Order

# name@bank: letters, digits, dot, dash and underscore before the @; a bank handle after it.
VPA_RE = re.compile(r"^[A-Za-z0-9._-]{1,256}@[A-Za-z][A-Za-z0-9]{1,63}$")


def major_units(minor: int) -> str:
    """Minor units to the decimal string payment apps expect: 212415 -> "2124.15"."""
    return f"{minor // 100}.{minor % 100:02d}"


def qr_data_uri(text: str) -> str:
    """Encode ``text`` as a QR code and return it as an SVG data URI for an ``<img src>``."""
    import qrcode
    import qrcode.image.svg

    buf = io.BytesIO()
    qrcode.make(text, image_factory=qrcode.image.svg.SvgPathImage, box_size=10, border=2).save(buf)
    return "data:image/svg+xml;base64," + base64.b64encode(buf.getvalue()).decode()


class UpiManual(PaymentProvider):
    """UPI to the business's own UPI ID, for INR orders."""

    key = "upi"
    label = "UPI"
    kind = "manual"
    currencies = ("inr",)
    reference_label = "UPI reference number (UTR)"
    settings_fields = (
        SettingField("vpa", "UPI ID", hint="Customers pay to this ID; shown with a QR code for the exact amount.",
                     placeholder="yourname@okhdfcbank"),
        SettingField("payee_name", "Payee name", hint="The name customers see in their UPI app."),
    )

    def validate_settings(self, values: Mapping[str, Any]) -> dict[str, str]:
        """Check the UPI ID looks like name@bank and a payee name comes with it. Blank turns UPI off."""
        vpa = str(values.get("vpa") or "").strip()
        payee = str(values.get("payee_name") or "").strip()[:100]
        if vpa and not VPA_RE.match(vpa):
            raise VhealthError(422, "invalid_upi", "UPI ID looks like name@bank, for example yourname@okhdfcbank")
        if vpa and not payee:
            raise VhealthError(422, "invalid_upi", "Add the payee name customers should see in their UPI app")
        return {"vpa": vpa, "payee_name": payee}

    def pay_options(self, order: "Order", settings: Mapping[str, Any]) -> dict[str, Any]:
        """A UPI deep link (``upi://pay``) for the exact amount, as a QR code and a phone link."""
        uri = "upi://pay?" + urlencode({
            "pa": settings["vpa"], "pn": settings["payee_name"], "am": major_units(order.amount),
            "cu": "INR", "tn": f"VHealth order {order.id}",
        }, quote_via=quote)
        return {
            "instructions": f"Scan with any UPI app, or pay to the UPI ID below. Payee: {settings['payee_name']}.",
            "qr": qr_data_uri(uri),
            "qr_alt": f"UPI QR code to pay to {settings['vpa']}",
            "copy": [{"label": "UPI ID", "value": settings["vpa"]}],
            "link": {"url": uri, "label": "Open in a UPI app", "mobile_only": True},
        }
