"""Billing tables: billing accounts, subscriptions, orders, invoices and payments, provider webhook events."""
from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    JSON,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


def _utcnow() -> datetime:
    """Current UTC time; the default for created/updated columns."""
    return datetime.now(timezone.utc)


class BillingAccount(Base):
    """Who is billed: one per owner (an organization, or a user for personal plans). Holds the billing email, country and GSTIN (``tax_id``)."""
    __tablename__ = "billing_accounts"
    __table_args__ = (
        Index("ix_billing_accounts_owner", "owner_type", "owner_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    owner_type: Mapped[str] = mapped_column(String(16), nullable=False)
    owner_id: Mapped[int] = mapped_column(Integer, nullable=False)
    provider: Mapped[str] = mapped_column(String(16), nullable=False)
    provider_customer_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    billing_email: Mapped[str | None] = mapped_column(String(320), nullable=True)
    currency: Mapped[str] = mapped_column(String(8), nullable=False, default="usd")
    country: Mapped[str | None] = mapped_column(String(2), nullable=True)
    tax_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    address_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="active")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow
    )


class Subscription(Base):
    """An owner's plan over time: pinned plan version and price, status (trialing/active/canceled/...), current period and trial dates. Orders create them."""
    __tablename__ = "subscriptions"
    __table_args__ = (
        Index("ix_subscriptions_owner", "owner_type", "owner_id"),
        Index("ix_subscriptions_status", "status"),
        Index("ix_subscriptions_provider", "provider", "provider_subscription_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    owner_type: Mapped[str] = mapped_column(String(16), nullable=False)
    owner_id: Mapped[int] = mapped_column(Integer, nullable=False)
    plan_version_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("plan_versions.id", ondelete="RESTRICT"), nullable=False
    )
    plan_price_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("plan_prices.id", ondelete="RESTRICT"), nullable=False
    )
    billing_account_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("billing_accounts.id", ondelete="RESTRICT"), nullable=False
    )
    provider: Mapped[str] = mapped_column(String(16), nullable=False)
    provider_subscription_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="trialing")
    currency: Mapped[str] = mapped_column(String(8), nullable=False, default="usd")
    interval: Mapped[str] = mapped_column(String(8), nullable=False, default="month")
    unit_amount: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    quantity: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    trial_days_snapshot: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    trial_started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    trial_ends_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    current_period_start: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    current_period_end: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cancel_at_period_end: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    canceled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    coupon_redemption_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    spend_cap_micros: Mapped[int | None] = mapped_column(Integer, nullable=True)
    metadata_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow
    )


class Order(Base):
    """One purchase: what was bought at what price, how it was paid, and the admin's decision.

    snapshot_json freezes the plan, price, coupon and buyer at checkout, so the order reads the same
    after plans or coupons change. payment_json holds the customer's proof or the provider's references.
    """
    __tablename__ = "orders"
    __table_args__ = (
        Index("ix_orders_owner", "owner_type", "owner_id"),
        Index("ix_orders_status", "status"),
        Index("ix_orders_ticket", "ticket_id"),
        Index("ix_orders_renews", "renews_subscription_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    owner_type: Mapped[str] = mapped_column(String(16), nullable=False)
    owner_id: Mapped[int] = mapped_column(Integer, nullable=False)
    user_id: Mapped[int | None] = mapped_column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    plan_version_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("plan_versions.id", ondelete="RESTRICT"), nullable=False
    )
    plan_price_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("plan_prices.id", ondelete="RESTRICT"), nullable=False
    )
    currency: Mapped[str] = mapped_column(String(8), nullable=False)
    interval: Mapped[str] = mapped_column(String(8), nullable=False)
    list_amount: Mapped[int] = mapped_column(Integer, nullable=False)
    amount: Mapped[int] = mapped_column(Integer, nullable=False)
    coupon_redemption_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # pending -> awaiting_approval -> paid | payment_failed; pending -> paid (hosted/free); pending -> canceled
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="pending")
    method: Mapped[str | None] = mapped_column(String(16), nullable=True)
    snapshot_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    payment_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    ticket_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("support_tickets.id", ondelete="SET NULL"), nullable=True
    )
    subscription_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("subscriptions.id", ondelete="SET NULL"), nullable=True
    )
    # Set on a renewal: the live subscription this order extends by one period when paid.
    renews_subscription_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    decided_by_user_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    decision_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    paid_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow
    )


class SubscriptionItem(Base):
    """A metered line on a subscription (reserved for overage billing)."""
    __tablename__ = "subscription_items"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    subscription_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("subscriptions.id", ondelete="CASCADE"), nullable=False
    )
    meter_key: Mapped[str] = mapped_column(String(32), nullable=False)
    quantity: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    unit_amount: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    provider_item_id: Mapped[str | None] = mapped_column(String(255), nullable=True)


class Invoice(Base):
    """A GST invoice for one paid order: ``queued`` until the worker gives it the next number
    of the financial year and freezes what it prints in ``document_json`` (``issued``). Amounts are minor units."""
    __tablename__ = "invoices"
    __table_args__ = (
        Index("ix_invoices_subscription", "subscription_id"),
        Index("ix_invoices_status", "status"),
        UniqueConstraint("order_id", name="uq_invoices_order"),
        UniqueConstraint("financial_year", "sequence", name="uq_invoices_number"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    subscription_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("subscriptions.id", ondelete="SET NULL"), nullable=True
    )
    billing_account_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("billing_accounts.id", ondelete="RESTRICT"), nullable=False
    )
    provider: Mapped[str] = mapped_column(String(16), nullable=False)
    provider_invoice_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    number: Mapped[str | None] = mapped_column(String(64), nullable=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="draft")
    currency: Mapped[str] = mapped_column(String(8), nullable=False, default="usd")
    subtotal: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    tax: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    total: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    amount_paid: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    amount_due: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    period_start: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    period_end: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    issued_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    paid_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    pdf_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    pdf_local_path: Mapped[str | None] = mapped_column(String(500), nullable=True)
    metadata_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)
    order_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("orders.id", name="fk_invoices_order", ondelete="RESTRICT"), nullable=True
    )
    financial_year: Mapped[str | None] = mapped_column(String(7), nullable=True)  # "2026-27", set when issued
    sequence: Mapped[int | None] = mapped_column(Integer, nullable=True)  # 1, 2, … within the financial year
    document_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)  # everything the PDF prints, frozen at issue
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)  # why the last attempt to issue failed
    attempted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class InvoiceLine(Base):
    """One line of an invoice: base plan or a metered overage."""
    __tablename__ = "invoice_lines"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    invoice_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("invoices.id", ondelete="CASCADE"), nullable=False
    )
    description: Mapped[str] = mapped_column(String(500), nullable=False)
    quantity: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    unit_amount: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    amount: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    meter_key: Mapped[str | None] = mapped_column(String(32), nullable=True)
    period_start: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    period_end: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    metadata_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)


class Payment(Base):
    """A payment recorded against an invoice (provider id, amount, status)."""
    __tablename__ = "payments"
    __table_args__ = (
        Index("ix_payments_invoice", "invoice_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    invoice_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("invoices.id", ondelete="SET NULL"), nullable=True
    )
    provider: Mapped[str] = mapped_column(String(16), nullable=False)
    provider_payment_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    amount: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    currency: Mapped[str] = mapped_column(String(8), nullable=False, default="usd")
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    failure_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    failure_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    paid_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)


class CreditNote(Base):
    """A GST credit note against an issued invoice: own number series, ``amount`` credited with
    tax included, ``tax`` the GST part, everything printed frozen in ``document_json``."""
    __tablename__ = "credit_notes"
    __table_args__ = (
        UniqueConstraint("financial_year", "sequence", name="uq_credit_notes_number"),
        Index("ix_credit_notes_invoice", "invoice_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    invoice_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("invoices.id", ondelete="SET NULL"), nullable=True
    )
    provider: Mapped[str] = mapped_column(String(16), nullable=False)
    provider_credit_note_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    amount: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    currency: Mapped[str] = mapped_column(String(8), nullable=False, default="usd")
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    issued_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    pdf_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    number: Mapped[str | None] = mapped_column(String(32), nullable=True)  # "VHCN/26-27/00001"
    financial_year: Mapped[str | None] = mapped_column(String(7), nullable=True)
    sequence: Mapped[int | None] = mapped_column(Integer, nullable=True)
    tax: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    document_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    created_by_user_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("users.id", name="fk_credit_notes_user", ondelete="SET NULL"), nullable=True
    )


class SellerImage(Base):
    """One version of the invoice logo or signature. Private: no endpoint ever returns ``png``.

    ``current`` marks the one new documents use. Invoices and credit notes record the id they were issued
    with (``document_json["images"]``) and set ``used``; a replaced or deleted version is removed unless it
    is used, in which case it is kept (``current`` false) so those documents keep printing it.
    """
    __tablename__ = "seller_images"
    __table_args__ = (Index("ix_seller_images_kind", "kind", "current"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)  # "logo" or "signature"
    png: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)  # re-encoded PNG, no EXIF
    current: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    used: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)


class BillingEvent(Base):
    """A webhook delivery from a payment provider; unique per (provider, event_id) so each is processed once."""
    __tablename__ = "billing_events"
    __table_args__ = (
        UniqueConstraint("provider", "event_id", name="uq_billing_event"),
        Index("ix_billing_events_status", "status"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    provider: Mapped[str] = mapped_column(String(16), nullable=False)
    event_id: Mapped[str] = mapped_column(String(255), nullable=False)
    event_type: Mapped[str] = mapped_column(String(128), nullable=False)
    payload_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)


class DunningAttempt(Base):
    """A scheduled retry for a failed payment (reserved)."""
    __tablename__ = "dunning_attempts"
    __table_args__ = (
        Index("ix_dunning_subscription", "subscription_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    subscription_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("subscriptions.id", ondelete="CASCADE"), nullable=False
    )
    invoice_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("invoices.id", ondelete="SET NULL"), nullable=True
    )
    attempt_number: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    scheduled_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    attempted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="scheduled")
    error: Mapped[str | None] = mapped_column(Text, nullable=True)