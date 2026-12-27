"""The contract every payment method implements.

A payment method ("provider") is one way a customer can pay an order. There are two kinds:

- ``manual``: the customer pays us outside the platform (UPI to our bank, PayPal to our account)
  and then reports it with "I have paid"; an admin checks the money arrived and approves.
- ``hosted``: a payment company runs the payment page (Razorpay) and tells us by a signed webhook
  that it was paid; the order is marked paid automatically.

To add a method, subclass :class:`PaymentProvider` in its own module under ``app/payments/``,
then list it in ``app/payments/registry.py``. Nothing else in the code needs to change: checkout,
the console order page and the admin Settings page all read what the provider declares here.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Mapping

from app.core.errors import VhealthError

if TYPE_CHECKING:
    from app.models.billing import Order


@dataclass(frozen=True)
class SettingField:
    """One admin-editable setting of a payment method, drawn on the admin Settings page.

    Values are stored together in the platform setting ``payments.<provider key>``.
    Secrets (API keys) never go here: they belong in ``.env`` and are read by the provider itself.
    """

    name: str  # key inside the stored settings dict, e.g. "vpa"
    label: str  # field label in the admin form, e.g. "UPI ID"
    hint: str = ""  # one line of help under the field
    placeholder: str = ""  # an example value, never a label
    required: bool = True  # the method is offered to customers only when every required field is set


@dataclass(frozen=True)
class HostedPayment:
    """A started hosted payment: where to send the customer, and references to keep on the order."""

    url: str
    reference: dict[str, Any] = field(default_factory=dict)  # e.g. {"payment_link_id": "plink_..."}


@dataclass(frozen=True)
class ProviderPayment:
    """A payment a hosted provider reported through its webhook, already signature-checked."""

    event_id: str  # unique per webhook delivery; repeats are processed once
    event_type: str  # the provider's event name, stored for the audit trail
    order_id: str | None  # our order id, from the metadata we sent when starting the payment
    currency: str  # lower-case ISO code, e.g. "inr"
    amount_paid: int  # minor units (paise, cents)
    reference: dict[str, Any] = field(default_factory=dict)  # provider ids to keep on the order


class PaymentProvider:
    """Base class for payment methods. Subclasses set the class attributes and override methods.

    Class attributes:
        key: stable id stored on orders and in URLs (``/billing/webhooks/<key>``); never change it.
        label: name customers and admins see, e.g. "UPI".
        kind: ``"manual"`` or ``"hosted"`` (see the module docstring).
        currencies: lower-case currency codes this method can take, e.g. ``("inr",)``.
        settings_fields: admin-editable settings (see :class:`SettingField`).
        reference_label: manual methods only; the label of the transaction-ID field in "I have paid".
        env_note: one line for the admin Settings page about what must be set in ``.env``, if anything.
    """

    key: str = ""
    label: str = ""
    kind: str = "manual"
    currencies: tuple[str, ...] = ()
    settings_fields: tuple[SettingField, ...] = ()
    reference_label: str = "Transaction ID"
    env_note: str = ""

    def is_ready(self, settings: Mapping[str, Any]) -> bool:
        """Whether this method is configured enough to offer to customers.

        Args:
            settings: the stored admin settings for this method (may be empty).
        Returns:
            True when every required settings field has a value. Providers that need ``.env``
            keys override this to check them too.
        """
        return all(settings.get(f.name) for f in self.settings_fields if f.required)

    def validate_settings(self, values: Mapping[str, Any]) -> dict[str, str]:
        """Clean what an admin typed on the Settings page before it is stored.

        Args:
            values: raw form values keyed by field name.
        Returns:
            The cleaned values for every declared field (blank strings switch the method off).
        Raises:
            VhealthError(422): with a message the admin can act on, when a value is invalid.
        """
        return {f.name: str(values.get(f.name) or "").strip() for f in self.settings_fields}

    def pay_options(self, order: "Order", settings: Mapping[str, Any]) -> dict[str, Any]:
        """What the customer's order page shows for this method.

        Args:
            order: the order being paid; ``order.amount`` is what to collect, in minor units.
            settings: this method's stored admin settings.
        Returns:
            A dict the console renders generically. All keys are optional:
            ``instructions`` (one sentence), ``qr`` (an image data URI) with ``qr_alt``,
            ``copy`` (a list of ``{"label", "value"}`` the customer can copy) and
            ``link`` (``{"url", "label", "mobile_only"}``).
        """
        return {}

    def start_payment(self, order: "Order", settings: Mapping[str, Any], return_url: str,
                      buyer_email: str | None) -> HostedPayment:
        """Hosted methods: create the provider's payment page for exactly ``order.amount``.

        Args:
            order: the order to pay; send ``order.id`` as metadata so the webhook can find it.
            settings: this method's stored admin settings.
            return_url: the console order page the provider should send the customer back to.
            buyer_email: prefilled on the provider's page when known.
        Returns:
            The page URL and any provider references to keep on the order.
        """
        raise VhealthError(422, "invalid_method", f"{self.label} doesn't take payments online")

    def parse_webhook(self, body: bytes, headers: Mapping[str, str]) -> ProviderPayment | None:
        """Hosted methods: verify a webhook's signature and read the payment out of it.

        Args:
            body: the raw request body (signatures are computed over these exact bytes).
            headers: the request headers.
        Returns:
            The reported payment, or None for events that don't concern orders (acknowledged and ignored).
        Raises:
            VhealthError(400): bad signature. VhealthError(503): webhook secret not configured.
        """
        raise VhealthError(404, "not_found", "No webhooks for this payment method")
