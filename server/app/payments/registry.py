"""Installed payment methods, which ones are switched on, and their stored settings.

Switching on: ``PAYMENT_PROVIDERS`` in ``.env`` lists provider keys in the order customers see them
(default ``upi,paypal``). A listed method is offered for an order when it takes the order's currency
and :meth:`PaymentProvider.is_ready` says it is configured (admin Settings and/or ``.env`` keys).

Adding a method: write a :class:`~app.payments.base.PaymentProvider` subclass in its own module
and add an instance to ``INSTALLED`` below. That is the only change needed.
"""
from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.payments.base import PaymentProvider
from app.payments.manual_paypal import PayPalManual
from app.payments.manual_upi import UpiManual
from app.payments.razorpay import Razorpay
from app.services import settings_service

INSTALLED: dict[str, PaymentProvider] = {p.key: p for p in (UpiManual(), PayPalManual(), Razorpay())}


def get(key: str | None) -> PaymentProvider | None:
    """The installed provider with this key, or None."""
    return INSTALLED.get(key or "")


def enabled_keys() -> list[str]:
    """Provider keys switched on in ``PAYMENT_PROVIDERS``, in display order (unknown keys ignored)."""
    keys = [k.strip() for k in get_settings().payment_providers.split(",")]
    return [k for k in keys if k in INSTALLED]


def settings_key(provider: PaymentProvider) -> str:
    """The platform setting that stores a provider's admin settings, e.g. ``payments.upi``."""
    return f"payments.{provider.key}"


def stored_settings(platform_db: Session, provider: PaymentProvider) -> dict[str, Any]:
    """A provider's admin settings as stored (empty dict when never saved)."""
    return settings_service.get_setting(platform_db, settings_key(provider)) or {}


def available(platform_db: Session, currency: str) -> list[tuple[PaymentProvider, dict[str, Any]]]:
    """Methods a customer can use for an order in ``currency``: switched on, right currency, configured.

    Returns:
        ``(provider, settings)`` pairs in display order.
    """
    out = []
    for key in enabled_keys():
        provider = INSTALLED[key]
        settings = stored_settings(platform_db, provider)
        if currency in provider.currencies and provider.is_ready(settings):
            out.append((provider, settings))
    return out


def find_available(platform_db: Session, key: str, currency: str) -> tuple[PaymentProvider, dict[str, Any]] | None:
    """The ``(provider, settings)`` pair for ``key`` if a customer may use it for ``currency``, else None."""
    return next(((p, s) for p, s in available(platform_db, currency) if p.key == key), None)
