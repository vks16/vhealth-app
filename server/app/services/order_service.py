"""Orders and payments.

Checkout creates an order: a frozen snapshot of plan, price, coupon and buyer, with the coupon use
taken at once (and given back if the payment is rejected or the order abandoned). The customer pays
the order's amount, already discounted, with one of the payment methods in ``app/payments``:

- hosted (Razorpay payment link): the provider's webhook marks the order paid;
- manual (UPI to our UPI ID, PayPal to our PayPal.Me link): "I have paid" sends the transaction ID,
  amount, time and, when object storage is configured, a screenshot. That opens a billing ticket
  carrying the whole order and emails the admins, who approve (subscription active) or reject with
  a message (emailed to the buyer; order payment_failed).

A zero-amount order (100% coupon) is paid at once. Each order pays one billing period. A renewal
order (``renews_subscription_id``) extends the live subscription by one period instead of starting a
new one; renewal_service creates them before a period ends.
This module never names a payment method: it asks the registry what each one supports.
"""
from __future__ import annotations

import hashlib
import logging
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.errors import VhealthError
from app.core.security import ensure_utc
from app.models.billing import BillingAccount, Order, Subscription
from app.models.platform import User
from app.models.pricing import Coupon, CouponRedemption, CouponVersion, Plan, PlanPrice, PlanVersion
from app.payments import registry
from app.services import (
    billing_service, coupon_service, customer_billing_service, email_service, invoice_service, object_storage,
    pricing_service, settings_service, support_service,
)

logger = logging.getLogger(__name__)

LIVE_STATUSES = ("trialing", "active", "past_due", "unpaid")  # subscription statuses that count as "has a plan"
OPEN_STATUSES = ("pending", "awaiting_approval")  # order statuses that can still be paid, approved or rejected
FREE_METHOD = "coupon"  # order.method for a zero-amount order paid at once by a 100% coupon
ADMIN_METHOD = "admin"  # order.method for a subscription an admin added (renewal_service.admin_grant)
PENDING_TTL = timedelta(days=3)  # unpaid orders give their coupon use back after this


# --- Payment methods (read from app/payments; no method is named here) ---

def method_label(key: str | None) -> str:
    """Human name of a payment method key for tickets and emails, e.g. "upi" -> "UPI"."""
    if key == FREE_METHOD:
        return "coupon (free)"
    if key == ADMIN_METHOD:
        return "added by an admin"
    provider = registry.get(key)
    return provider.label if provider else (key or "unknown")


def methods_for(platform_db: Session, currency: str) -> list[str]:
    """Keys of the payment methods a customer can use for an order in ``currency``, in display order."""
    return [p.key for p, _ in registry.available(platform_db, currency)]


def money(minor: int, currency: str) -> str:
    """Format minor units for tickets and emails: (212415, "inr") -> "₹2,124.15"; negatives keep a minus."""
    sign = "-" if minor < 0 else ""
    return f"{sign}{'₹' if currency == 'inr' else '$'}{abs(minor) / 100:,.2f}"


def pay_options(platform_db: Session, order: Order) -> dict[str, Any]:
    """Everything the console order page needs to let the customer pay ``order``.

    Returns:
        ``{"methods": [...], "proof_upload": bool}``. Each method has ``key``, ``label``, ``kind``
        (``manual``/``hosted``), ``reference_label`` and whatever its provider's ``pay_options`` adds
        (instructions, QR, values to copy, a link). ``proof_upload`` says whether "I have paid"
        requires a screenshot (object storage configured).
    """
    methods = [
        {"key": p.key, "label": p.label, "kind": p.kind, "reference_label": p.reference_label, **p.pay_options(order, s)}
        for p, s in registry.available(platform_db, order.currency)
    ]
    return {"methods": methods, "proof_upload": object_storage.enabled()}


def payment_methods_admin(platform_db: Session) -> dict[str, Any]:
    """Every installed payment method with its status and settings, for the admin Settings page.

    Returns:
        ``{"providers": [...], "proof_uploads": bool}``; each provider has ``key``, ``label``, ``kind``,
        ``currencies``, ``enabled`` (listed in ``PAYMENT_PROVIDERS``), ``ready`` (configured), ``env_note``
        and ``fields`` (its settings fields with current values).
    """
    enabled = registry.enabled_keys()
    providers = []
    for p in registry.INSTALLED.values():
        stored = registry.stored_settings(platform_db, p)
        providers.append({
            "key": p.key, "label": p.label, "kind": p.kind, "currencies": list(p.currencies),
            "enabled": p.key in enabled, "ready": p.is_ready(stored), "env_note": p.env_note,
            "fields": [{"name": f.name, "label": f.label, "hint": f.hint, "placeholder": f.placeholder,
                        "required": f.required, "value": stored.get(f.name, "")} for f in p.settings_fields],
        })
    providers.sort(key=lambda x: (not x["enabled"], enabled.index(x["key"]) if x["enabled"] else 0))
    return {"providers": providers, "proof_uploads": object_storage.enabled()}


def save_method_settings(platform_db: Session, key: str, values: dict[str, Any], actor_id: int) -> dict[str, Any]:
    """Validate and store one payment method's admin settings (blank values switch it off).

    Raises:
        VhealthError(404): no such method, or it has nothing to set. VhealthError(422): invalid value.
    """
    provider = registry.get(key)
    if provider is None or not provider.settings_fields:
        raise VhealthError(404, "not_found", "That payment method has no settings")
    clean = provider.validate_settings(values)
    settings_service.set_setting(platform_db, registry.settings_key(provider), clean, value_type="json",
                                 category="payments", changed_by=actor_id)
    return clean


# --- Creating and closing orders ---

def create(platform_db: Session, *, owner_type: str, owner_id: int, owner_name: str, country: str | None, user: User,
           plan: Plan, pv: PlanVersion, price: PlanPrice, amount: int,
           coupon: Coupon | None = None, cv: CouponVersion | None = None,
           renews: Subscription | None = None) -> Order:
    """Insert the order with its snapshot. The coupon use is taken first, so a refusal writes nothing.

    Args:
        renews: the live subscription this order renews; paying it extends that subscription by one period.
    """
    red = coupon_service.redeem(platform_db, cv, owner_type, owner_id, user, None, price, amount) if cv else None
    gst = None
    if price.currency == "inr":
        base, tax = pricing_service.gst_split(amount)
        gst = {"rate_percent": pricing_service.gst_rate_percent(), "base": base, "gst": tax}
    order = Order(
        owner_type=owner_type, owner_id=owner_id, user_id=user.id, plan_version_id=pv.id, plan_price_id=price.id,
        currency=price.currency, interval=price.interval, list_amount=price.unit_amount, amount=amount,
        coupon_redemption_id=red.id if red else None, status="pending", payment_json={},
        renews_subscription_id=renews.id if renews else None,
        snapshot_json={
            "plan": {"code": plan.code, "name": plan.name, "version": pv.version},
            "interval": price.interval, "currency": price.currency,
            "list_amount": price.unit_amount, "discount": price.unit_amount - amount, "amount": amount, "gst": gst,
            "coupon": coupon_service.terms_out(platform_db, coupon, cv) if cv else None,
            "trial_days": pv.trial_days, "limits": pv.limits_json or {}, "features": pv.features_json or {},
            "buyer": {"user_id": user.id, "email": user.email, "name": user.full_name},
            "owner": {"type": owner_type, "id": owner_id, "name": owner_name, "billing_country": country,
                      "gstin": _owner_gstin(platform_db, owner_type, owner_id)},
            "renewal": {"subscription_id": renews.id, "period_end": iso(renews.current_period_end)} if renews else None,
        },
    )
    platform_db.add(order)
    platform_db.commit()
    platform_db.refresh(order)
    return order


def iso(dt: datetime | None) -> str | None:
    """A stored datetime as an ISO string in UTC (SQLite returns it without a zone)."""
    return ensure_utc(dt).isoformat() if dt else None


def _owner_gstin(platform_db: Session, owner_type: str, owner_id: int) -> str | None:
    """The buyer's GST number from their billing account, frozen into the order for the invoice."""
    ba = platform_db.query(BillingAccount).filter(
        BillingAccount.owner_type == owner_type, BillingAccount.owner_id == owner_id).first()
    return ba.tax_id if ba else None


def _close(platform_db: Session, order: Order, status: str) -> None:
    """End an unpaid or pending order (canceled or payment_failed) and give back its coupon use."""
    coupon_service.release(platform_db, order.coupon_redemption_id)
    order.coupon_redemption_id = None  # the snapshot keeps the coupon terms
    order.status = status


def cancel_pending(platform_db: Session, owner_type: str, owner_id: int) -> None:
    """A new checkout replaces unpaid orders and gives back their coupon uses."""
    for order in platform_db.query(Order).filter(
        Order.owner_type == owner_type, Order.owner_id == owner_id, Order.status == "pending"
    ):
        _close(platform_db, order, "canceled")
    platform_db.flush()


def awaiting_approval(platform_db: Session, owner_type: str, owner_id: int) -> Order | None:
    """The owner's order whose payment is waiting for an admin, if any (blocks paying twice)."""
    return platform_db.query(Order).filter(
        Order.owner_type == owner_type, Order.owner_id == owner_id, Order.status == "awaiting_approval"
    ).first()


def expire_pending(platform_db: Session, now: datetime | None = None) -> int:
    """Worker job: unpaid orders older than PENDING_TTL are canceled so they stop holding coupon uses."""
    cutoff = (now or datetime.now(timezone.utc)) - PENDING_TTL
    stale = platform_db.query(Order).filter(Order.status == "pending", Order.created_at < cutoff).all()
    for order in stale:
        _close(platform_db, order, "canceled")
    if stale:
        platform_db.commit()
    return len(stale)


def fulfill(platform_db: Session, order: Order, method: str, payment: dict[str, Any] | None = None) -> Subscription:
    """Paid: end any trial and start the subscription for one billing period, or extend it for a renewal. Idempotent.

    Every paid order with an amount queues its invoice in the same commit (invoice_service).

    A renewal whose subscription is still active extends it (see :func:`_extend`); if that
    subscription has ended meanwhile, the order starts a new one from now like any other.

    Args:
        method: the payment method key that paid (or ``FREE_METHOD`` for a ₹0 order).
        payment: provider references or proof details to keep on the order.
    Returns:
        The new active subscription.
    Raises:
        VhealthError(409, "order_closed"): the order was rejected or canceled.
    """
    if order.status == "paid":
        return platform_db.query(Subscription).filter(Subscription.id == order.subscription_id).first()
    if order.status not in OPEN_STATUSES:
        raise VhealthError(409, "order_closed", f"Order #{order.id} is {order.status.replace('_', ' ')}")
    now = datetime.now(timezone.utc)
    live = billing_service.get_subscription(platform_db, order.owner_type, order.owner_id)
    if order.renews_subscription_id and live is not None and live.id == order.renews_subscription_id \
            and live.status == "active":
        sub = _extend(platform_db, live, order)
        order.status, order.method, order.subscription_id, order.paid_at = "paid", method, sub.id, now
        if payment:
            order.payment_json = {**(order.payment_json or {}), **payment}
        invoice_service.queue_for_order(platform_db, order, sub)
        platform_db.commit()
        return sub
    if live is not None and live.status in LIVE_STATUSES:
        live.status, live.ended_at = "canceled", now  # the trial this order pays for
    ba = platform_db.query(BillingAccount).filter(
        BillingAccount.owner_type == order.owner_type, BillingAccount.owner_id == order.owner_id
    ).first() or billing_service.create_billing_account(
        platform_db, order.owner_type, order.owner_id, "manual",
        billing_email=(order.snapshot_json.get("buyer") or {}).get("email"),
        country=(order.snapshot_json.get("owner") or {}).get("billing_country"),
    )
    # Prepaid: nothing renews automatically, so the subscription is "manual" whatever paid for it.
    sub = billing_service.create_subscription(
        platform_db, order.owner_type, order.owner_id, order.plan_version_id, order.plan_price_id, ba.id, "manual",
        coupon_redemption_id=order.coupon_redemption_id,
    )
    red = platform_db.query(CouponRedemption).filter(CouponRedemption.id == order.coupon_redemption_id).first() \
        if order.coupon_redemption_id else None
    if red is not None:
        red.subscription_id = sub.id
    order.status, order.method, order.subscription_id, order.paid_at = "paid", method, sub.id, now
    if payment:
        order.payment_json = {**(order.payment_json or {}), **payment}
    invoice_service.queue_for_order(platform_db, order, sub)
    platform_db.commit()
    return sub


def _extend(platform_db: Session, sub: Subscription, order: Order) -> Subscription:
    """Add one period of the order's interval to the subscription's end date, moving it to the order's plan version and price.

    The new period starts where the paid one ends, even when the payment was approved after that
    (renewal_service keeps a subscription active while its renewal waits for approval).
    """
    start = ensure_utc(sub.current_period_end) if sub.current_period_end else datetime.now(timezone.utc)
    sub.current_period_end = start + timedelta(days=pricing_service.PERIOD_DAYS.get(order.interval, 30))
    sub.plan_version_id, sub.plan_price_id = order.plan_version_id, order.plan_price_id
    sub.currency, sub.interval, sub.unit_amount = order.currency, order.interval, order.list_amount
    sub.coupon_redemption_id = order.coupon_redemption_id
    if order.coupon_redemption_id:
        red = platform_db.query(CouponRedemption).filter(CouponRedemption.id == order.coupon_redemption_id).first()
        if red is not None:
            red.subscription_id = sub.id
    return sub


# --- Manual payments: "I have paid", approve, reject ---

def submit_proof(platform_db: Session, order: Order, user: User, *, method: str, transaction_id: str, amount: str,
                 paid_at: str, payer_name: str = "", note: str = "", file: bytes | None = None) -> Order:
    """"I have paid" for a manual payment method: record the proof, open a billing ticket with the whole order, email the admins.

    Args:
        method: a manual method key available for the order's currency (e.g. "upi").
        transaction_id: UTR / PayPal id. amount: what they paid, in major units ("2124.15").
        paid_at: their local time ("2026-12-01T14:30"). file: screenshot bytes, required when object storage is on.
    Raises:
        VhealthError(409) already submitted, order closed, or billing details incomplete (``billing_details_required``);
            (422) invalid details, method or file.
    """
    if order.status == "awaiting_approval":
        raise VhealthError(409, "already_submitted", "We already have your payment details for this order. We'll email you once it's checked.")
    if order.status != "pending":
        raise VhealthError(409, "order_closed", f"Order #{order.id} is {order.status.replace('_', ' ')}")
    customer_billing_service.require_complete(platform_db, order.owner_type, order.owner_id, order.currency == "inr")
    found = registry.find_available(platform_db, method, order.currency)
    if found is None or found[0].kind != "manual":
        raise VhealthError(422, "invalid_method", "Choose how you paid")
    txn = transaction_id.strip()
    if not 4 <= len(txn) <= 100:
        raise VhealthError(422, "invalid_payment", "Enter the transaction ID (the UTR or reference number for UPI)")
    try:
        paid_minor = int((Decimal(amount.strip().replace(",", "")) * 100).to_integral_value())
    except (InvalidOperation, ValueError) as exc:
        raise VhealthError(422, "invalid_payment", "Enter the amount you paid, like 2124.15") from exc
    if paid_minor <= 0:
        raise VhealthError(422, "invalid_payment", "Enter the amount you paid")
    try:
        when = datetime.fromisoformat(paid_at.strip())
    except ValueError as exc:
        raise VhealthError(422, "invalid_payment", "Enter when you paid") from exc
    if when.tzinfo is None and when > datetime.now() + timedelta(days=1):
        raise VhealthError(422, "invalid_payment", "The payment time is in the future")

    screenshot = None
    if object_storage.enabled():
        if not file:
            raise VhealthError(422, "screenshot_required", "Attach a screenshot of the payment")
        if len(file) > object_storage.MAX_PROOF_BYTES:
            raise VhealthError(422, "file_too_large", "The screenshot must be 5 MB or smaller")
        ext, ctype = object_storage.sniff(file)
        key = f"payment-proofs/order-{order.id}/{uuid.uuid4().hex}.{ext}"
        object_storage.put(key, file, ctype)
        screenshot = {"key": key, "filename": f"order-{order.id}-payment.{ext}", "content_type": ctype,
                      "size": len(file), "sha256": hashlib.sha256(file).hexdigest()}

    order.payment_json = {
        "transaction_id": txn, "amount": paid_minor, "paid_at": paid_at.strip()[:40],
        "payer_name": payer_name.strip()[:200], "note": note.strip()[:1000],
        "submitted_by": user.email, "submitted_at": datetime.now(timezone.utc).isoformat(), "screenshot": screenshot,
    }
    order.method = method
    snap = order.snapshot_json
    ticket = support_service.create_ticket(
        platform_db, user.id, f"Payment for order #{order.id}: {snap['plan']['name']} ({order.interval}ly), "
        f"{money(order.amount, order.currency)} by {method_label(method)}",
        summary_text(order), org_id=order.owner_id if order.owner_type == "organization" else None,
        category="billing", priority="high",
    )
    if screenshot:
        from app.models.support import SupportTicketAttachment
        platform_db.add(SupportTicketAttachment(
            ticket_id=ticket.id, storage_key=screenshot["key"], filename=screenshot["filename"],
            content_type=screenshot["content_type"], size_bytes=screenshot["size"], checksum=screenshot["sha256"],
        ))
    order.status, order.ticket_id = "awaiting_approval", ticket.id
    platform_db.commit()
    _notify_admins(platform_db, order, ticket.id)
    return order


def approve(platform_db: Session, order: Order, admin: User, note: str = "") -> Subscription:
    """Admin approves a payment: the order is paid, the subscription starts, the ticket is answered and resolved, the buyer is emailed."""
    if order.status not in OPEN_STATUSES:
        raise VhealthError(409, "order_closed", f"Order #{order.id} is {order.status.replace('_', ' ')}")
    sub = fulfill(platform_db, order, order.method or "manual")
    order.decided_by_user_id, order.decided_at, order.decision_note = admin.id, datetime.now(timezone.utc), note.strip() or None
    platform_db.commit()
    until = f"until {sub.current_period_end:%d %b %Y}" if sub.current_period_end else "with no end date"
    text = f"Payment approved. {order.snapshot_json['plan']['name']} is active {until}."
    if note.strip():
        text += f"\n\n{note.strip()}"
    _reply_and_resolve(platform_db, order, admin, text)
    _email_buyer(platform_db, order, f"Payment received: {order.snapshot_json['plan']['name']} is active",
                 f"{text}\n\n{summary_text(order, with_payment=False)}\n\n"
                 f"Billing: {get_settings().console_base_url}/billing")
    return sub


def reject(platform_db: Session, order: Order, admin: User, message: str) -> Order:
    """Admin rejects a payment with a message: order payment_failed, coupon use returned, ticket answered and resolved, buyer emailed the message."""
    message = message.strip()
    if len(message) < 3:
        raise VhealthError(422, "message_required", "Tell the customer why the payment wasn't accepted")
    if order.status not in OPEN_STATUSES:
        raise VhealthError(409, "order_closed", f"Order #{order.id} is {order.status.replace('_', ' ')}")
    _close(platform_db, order, "payment_failed")
    order.decided_by_user_id, order.decided_at, order.decision_note = admin.id, datetime.now(timezone.utc), message[:2000]
    platform_db.commit()
    _reply_and_resolve(platform_db, order, admin, f"Payment not accepted.\n\n{message}")
    _email_buyer(platform_db, order, f"Payment not accepted for order #{order.id}",
                 f"We couldn't accept your payment for order #{order.id} "
                 f"({order.snapshot_json['plan']['name']}, {money(order.amount, order.currency)}).\n\n{message}\n\n"
                 f"You can start a new checkout at {get_settings().console_base_url}/billing, "
                 f"or contact support from the console.")
    return order


def _reply_and_resolve(platform_db: Session, order: Order, admin: User, text: str) -> None:
    """Post the admin's decision on the order's ticket and mark it resolved."""
    if order.ticket_id is None:
        return
    support_service.add_message(platform_db, order.ticket_id, "agent", admin.id, text)
    support_service.update_ticket_status(platform_db, order.ticket_id, "resolved", admin.id)


def _buyer_email(platform_db: Session, order: Order) -> str | None:
    """Who to email about an order: the buyer's current address, else the one in the snapshot."""
    user = platform_db.query(User).filter(User.id == order.user_id).first() if order.user_id else None
    return user.email if user else (order.snapshot_json.get("buyer") or {}).get("email")


def _email_buyer(platform_db: Session, order: Order, subject: str, body: str) -> None:
    """Queue an email to the order's buyer."""
    to = _buyer_email(platform_db, order)
    if to:
        email_service.queue_email(platform_db, to, subject, body, template="order_decision")


def _notify_admins(platform_db: Session, order: Order, ticket_id: int) -> None:
    """Email PLATFORM_ADMIN_EMAILS (else REPORT_EMAIL) that a payment is waiting, with a link to its ticket."""
    settings = get_settings()
    recipients = support_service.admin_recipients()
    subject = (f"Payment to approve: order #{order.id}, {money(order.amount, order.currency)} "
               f"by {method_label(order.method)}")
    body = f"{summary_text(order)}\n\nReview and approve or reject: {settings.admin_base_url}/tickets/{ticket_id}"
    for to in recipients:
        email_service.queue_email(platform_db, to, subject, body, template="payment_submitted")


def coupon_terms(coupon: dict[str, Any], currency: str) -> str:
    """A coupon's discount in words, e.g. "15% off", "10% off, up to ₹50.00", "₹500.00 off"."""
    if coupon["discount_type"] == "percent":
        cap = coupon.get("max_discount")
        return f"{coupon['percent_off']}% off" + (f", up to {money(cap, currency)}" if cap else "")
    return f"{money(coupon['amount_off'], currency)} off"


def summary_text(order: Order, with_payment: bool = True) -> str:
    """The order in plain text: the ticket's first message and the emails."""
    snap, cur = order.snapshot_json, order.currency
    owner = snap.get("owner") or {}
    lines = [
        f"Order #{order.id}: {snap['plan']['name']} (v{snap['plan']['version']}), {order.interval}ly",
        f"{'Organization' if owner.get('type') == 'organization' else 'Account'}: {owner.get('name')} (#{owner.get('id')}), "
        f"billing country {owner.get('billing_country') or 'not set'}, GSTIN {owner.get('gstin') or 'none'}",
        f"Buyer: {(snap.get('buyer') or {}).get('email')}",
    ]
    renewal = snap.get("renewal")
    if renewal:
        ends = (renewal.get("period_end") or "")[:10] or "the current end date"
        lines.append(f"Renewal of subscription #{renewal['subscription_id']}: adds one {order.interval} from {ends}")
    lines += ["", f"List price: {money(snap['list_amount'], cur)}"]
    coupon = snap.get("coupon")
    if coupon:
        lines.append(f"Coupon {coupon['code']} ({coupon_terms(coupon, cur)}): {money(-snap['discount'], cur)}")
    total = f"To pay: {money(order.amount, cur)}"
    if snap.get("gst"):
        total += f" (incl. GST {money(snap['gst']['gst'], cur)} on {money(snap['gst']['base'], cur)})"
    lines.append(total)
    p = order.payment_json or {}
    if with_payment and p.get("transaction_id"):
        lines += ["", f"Paid by {method_label(order.method)}",
                  f"Transaction ID: {p['transaction_id']}",
                  f"Amount paid: {money(p['amount'], cur)}" + ("" if p["amount"] == order.amount else "  (DOES NOT MATCH the order total)"),
                  f"Paid at: {p['paid_at']} (customer's local time)"]
        if p.get("payer_name"):
            lines.append(f"Payer: {p['payer_name']}")
        if p.get("note"):
            lines.append(f"Note: {p['note']}")
        lines.append("Screenshot: attached" if p.get("screenshot") else "Screenshot: none (uploads not configured)")
    return "\n".join(lines)


# --- Hosted payments (e.g. Razorpay payment links) ---

def start_hosted_payment(platform_db: Session, order: Order, method: str) -> str:
    """Start a hosted payment for exactly this order's amount; the provider's webhook marks it paid.

    Args:
        method: key of a hosted payment method available for the order's currency.
    Returns:
        The provider's payment page URL (the customer comes back to the console order page).
    Raises:
        VhealthError(409): the order can't be paid any more, or the buyer's billing details (printed on the
            invoice) aren't complete (``billing_details_required``). VhealthError(422): method not available.
    """
    if order.status != "pending":
        raise VhealthError(409, "order_closed", f"Order #{order.id} is {order.status.replace('_', ' ')}")
    customer_billing_service.require_complete(platform_db, order.owner_type, order.owner_id, order.currency == "inr")
    found = registry.find_available(platform_db, method, order.currency)
    if found is None or found[0].kind != "hosted":
        raise VhealthError(422, "invalid_method", "That payment method isn't available for this order")
    provider, settings = found
    started = provider.start_payment(order, settings, f"{get_settings().console_base_url}/billing/orders/{order.id}",
                                     _buyer_email(platform_db, order))
    order.payment_json = {**(order.payment_json or {}), **started.reference}
    platform_db.commit()
    return started.url


def provider_paid(platform_db: Session, order_id: Any, method: str, currency: str, amount_paid: int,
                  payment: dict[str, Any]) -> None:
    """Webhook: a hosted provider took a payment for an order.

    The order is paid only if it is still open, the currency matches and at least the order's amount
    arrived. Anything else (short payment, order replaced or expired) is kept on the order and opens a
    high-priority billing ticket so an admin can refund or activate by hand. Idempotent.

    Args:
        order_id: our order id as the provider echoed it back (string or int; anything else is ignored).
        method: the provider key, e.g. "razorpay". payment: provider references to keep on the order.
    """
    order = platform_db.query(Order).filter(Order.id == int(order_id)).first() if str(order_id or "").isdigit() else None
    if order is None:
        logger.warning("%s payment for unknown order %r", method, order_id)
        return
    if order.status == "paid":
        return
    if order.status in OPEN_STATUSES and currency.lower() == order.currency and amount_paid >= order.amount:
        fulfill(platform_db, order, method, payment)
        return
    # Money arrived but we can't apply it automatically (order replaced, or amount short): an admin sorts it out.
    order.payment_json = {**(order.payment_json or {}), "late_payment": {**payment, "amount": amount_paid, "currency": currency}}
    platform_db.commit()
    if order.user_id:
        support_service.create_ticket(
            platform_db, order.user_id, f"Check payment for order #{order.id} ({order.status.replace('_', ' ')})",
            f"{method_label(method)} reported a payment of {money(amount_paid, currency.lower())} for an order that is "
            f"{order.status.replace('_', ' ')}. Refund it or activate the plan by hand.\n\n{summary_text(order)}",
            org_id=order.owner_id if order.owner_type == "organization" else None, category="billing", priority="high",
        )


# --- Read models ---

def order_row(order: Order) -> dict[str, Any]:
    """An order for admin lists, from its frozen snapshot (no queries): who, what, how much, status and dates."""
    snap = order.snapshot_json or {}
    return {
        "id": order.id, "status": order.status, "method_label": method_label(order.method),
        "amount": order.amount, "currency": order.currency, "interval": order.interval,
        "owner_type": order.owner_type, "owner_id": order.owner_id,
        "owner_name": (snap.get("owner") or {}).get("name"), "buyer_email": (snap.get("buyer") or {}).get("email"),
        "plan_name": (snap.get("plan") or {}).get("name"), "coupon": (snap.get("coupon") or {}).get("code"),
        "ticket_id": order.ticket_id, "renews_subscription_id": order.renews_subscription_id,
        "created_at": iso(order.created_at), "paid_at": iso(order.paid_at),
    }


def order_out(platform_db: Session, order: Order, *, admin: bool = False) -> dict[str, Any]:
    """An order as the API returns it.

    Args:
        admin: True for the admin site: adds who decided, the owner, provider references and late-payment
            details. Customers never see storage keys or provider references.
    Returns:
        The order with its snapshot, payment details, ``method_label`` and, while pending, ``pay``
        (see :func:`pay_options`) and ``billing_missing`` (billing details to add before paying).
    """
    p = dict(order.payment_json or {})
    shot = p.pop("screenshot", None)
    if not admin:
        p.pop("late_payment", None)
    out: dict[str, Any] = {
        "id": order.id, "status": order.status, "method": order.method, "method_label": method_label(order.method),
        "currency": order.currency,
        "interval": order.interval, "list_amount": order.list_amount, "amount": order.amount,
        "snapshot": order.snapshot_json, "ticket_id": order.ticket_id, "subscription_id": order.subscription_id,
        "renews_subscription_id": order.renews_subscription_id,
        "decision_note": order.decision_note,
        "created_at": order.created_at.isoformat() if order.created_at else None,
        "paid_at": order.paid_at.isoformat() if order.paid_at else None,
        "decided_at": order.decided_at.isoformat() if order.decided_at else None,
        "payment": {k: v for k, v in p.items() if admin or k not in ("payment_link_id",)},
        "has_screenshot": bool(shot),
    }
    if order.status == "pending":
        out["pay"] = pay_options(platform_db, order)
        ba = customer_billing_service.account(platform_db, order.owner_type, order.owner_id)
        out["billing_missing"] = customer_billing_service.problems(  # paying is refused until this is empty
            dict(ba.address_json or {}) if ba else {}, ba.tax_id if ba else None, order.currency == "inr")
    if admin:
        decider = platform_db.query(User).filter(User.id == order.decided_by_user_id).first() if order.decided_by_user_id else None
        out["decided_by"] = decider.email if decider else None
        out["owner_type"], out["owner_id"] = order.owner_type, order.owner_id
    return out
