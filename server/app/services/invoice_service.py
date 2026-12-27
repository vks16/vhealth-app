"""GST invoices for paid orders: the queue, numbering and the frozen document.

Life of an invoice:

1. **Queued** (:func:`queue_for_order`): ``order_service.fulfill`` adds one ``invoices`` row in the same
   commit that marks an order paid, so no payment is ever left without an invoice. ₹0 / $0 orders
   (100%-off coupons) get none. A queued invoice has no number yet.
2. **Issued** (:func:`issue_pending`): the worker (``issue_invoices`` job, every poll) and the admin's
   "Run now" issue queued invoices, oldest payment first. Each gets the next number of the current
   financial year (India time) and a ``document_json`` holding everything the PDF prints: seller and
   buyer details as they were at that moment, amounts and taxes. Issued invoices never change.
3. **Downloaded**: ``invoice_pdf.render`` rebuilds the PDF from ``document_json`` on every download, so
   nothing but the database (and the private logo/signature files) needs backing up.

Rules followed:

* Numbers ``PREFIX/26-27/00001``: consecutive, unique within the financial year, at most 16
  characters, and a new series each year (CGST Rule 46(b)). ``(financial_year, sequence)`` is unique
  in the database, and an invoice is only issued by a conditional update on ``status = 'queued'``.
* Dated the day it is issued, in India time; the payment date is printed too. Rule 47 allows 30 days
  from the supply, so the admin page highlights invoices queued for 25 days or more.
* Tax: INR prices include GST (``order.snapshot_json["gst"]``). A buyer in the seller's state pays CGST +
  SGST (UTGST in union territories without a legislature), any other state IGST (IGST Act s.7–8, place
  of supply = the buyer's state, s.12(2)). USD orders are exports of services under LUT: IGST 0%, the
  endorsement and the LUT number, in USD only (the CA converts with the FIRA rate).

A queued invoice that can't be issued (buyer address missing, no LUT for an export) keeps the reason in
``last_error`` for the admin. The worker retries those every :data:`RETRY_AFTER`; "Run now" retries at once.
Nothing is issued while the seller's details are incomplete (billing_details_service.missing).
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core import gst
from app.core.security import ensure_utc
from app.models.billing import Invoice, Order, Subscription
from app.services import billing_details_service, customer_billing_service, pricing_service

logger = logging.getLogger(__name__)

QUEUED, ISSUED = "queued", "issued"
RETRY_AFTER = timedelta(hours=1)  # the worker retries a failed invoice this often
LATE_AFTER_DAYS = 25  # Rule 47 gives 30 days; the admin page warns from here
EXPORT_ENDORSEMENT = "SUPPLY MEANT FOR EXPORT UNDER BOND OR LETTER OF UNDERTAKING WITHOUT PAYMENT OF INTEGRATED TAX"


class InvoiceProblem(Exception):
    """Why one queued invoice can't be issued yet; saved as its ``last_error`` for the admin to fix."""


# --- Queue ---

def queue_for_order(db: Session, order: Order, sub: Subscription) -> Invoice | None:
    """Queue the invoice for a just-paid order (no commit; ``fulfill`` commits). Idempotent.

    The period is the one this payment bought: it ends at the subscription's new period end and starts
    one interval earlier (for a renewal, where the previous period ended).

    Returns:
        The queued invoice, or None for a zero-amount order.
    """
    if order.amount <= 0:
        return None
    existing = db.query(Invoice).filter(Invoice.order_id == order.id).first()
    if existing is not None:
        return existing
    end = ensure_utc(sub.current_period_end) if sub.current_period_end else None
    days = pricing_service.PERIOD_DAYS.get(order.interval, 30)
    invoice = Invoice(
        order_id=order.id, subscription_id=sub.id, billing_account_id=sub.billing_account_id,
        provider=order.method or "manual", status=QUEUED, currency=order.currency,
        total=order.amount, amount_paid=order.amount, amount_due=0, paid_at=order.paid_at,
        period_start=end - timedelta(days=days) if end else None, period_end=end, metadata_json={},
    )
    db.add(invoice)
    db.flush()
    return invoice


# --- Issuing ---

def issue_pending(db: Session, *, include_failed: bool) -> dict[str, Any]:
    """Issue queued invoices, oldest payment first. Commits after each one.

    Args:
        include_failed: also retry invoices that failed less than :data:`RETRY_AFTER` ago ("Run now").
    Returns:
        ``{"issued": count, "failed": [{"id", "order_id", "error"}], "missing": [seller details missing]}``.
        When ``missing`` isn't empty nothing was attempted.
    """
    missing = billing_details_service.missing(db)
    if missing:
        return {"issued": 0, "failed": [], "missing": missing}
    now = datetime.now(timezone.utc)
    query = db.query(Invoice.id).filter(Invoice.status == QUEUED, Invoice.order_id.isnot(None))
    if not include_failed:
        query = query.filter(or_(Invoice.last_error.is_(None), Invoice.attempted_at < now - RETRY_AFTER))
    ids = [row.id for row in query.order_by(Invoice.paid_at, Invoice.id)]
    seller = billing_details_service.get_details(db)
    issued, failed = 0, []
    for invoice_id in ids:
        invoice = db.get(Invoice, invoice_id)
        try:
            issued += _issue(db, invoice, seller, now)
        except IntegrityError:
            # Another run took this number at the same moment; stop and let the next run continue.
            db.rollback()
            logger.warning("invoice number clash while issuing invoice %s; will retry", invoice_id)
            break
        except Exception as exc:  # one bad invoice must not hold up the rest of the queue
            db.rollback()
            if isinstance(exc, InvoiceProblem):
                error = str(exc)
            else:
                logger.exception("could not issue invoice %s", invoice_id)
                error = f"Unexpected error ({type(exc).__name__}: {exc}). Details are in the server log."
            db.query(Invoice).filter(Invoice.id == invoice_id, Invoice.status == QUEUED).update(
                {"last_error": error, "attempted_at": now}, synchronize_session=False)
            db.commit()
            failed.append({"id": invoice_id, "order_id": invoice.order_id, "error": error})
    return {"issued": issued, "failed": failed, "missing": []}


def _issue(db: Session, invoice: Invoice, seller: dict[str, str], now: datetime) -> int:
    """Number one queued invoice and freeze its document. Returns 1 if issued, 0 if another run already did."""
    order = db.get(Order, invoice.order_id)
    issued_local = now.astimezone(gst.IST)
    year = gst.financial_year(now)
    sequence = (db.query(Invoice.sequence).filter(Invoice.financial_year == year)
                .order_by(Invoice.sequence.desc()).limit(1).scalar() or 0) + 1
    number = f"{seller['invoice_prefix']}/{year[2:4]}-{year[5:7]}/{sequence:05d}"
    doc = build_document(db, invoice, order, seller, number, issued_local)
    billing_details_service.mark_used(db, doc["images"])  # this invoice prints these versions for good
    taxes = sum(t["amount"] for t in doc["taxes"])
    done = db.query(Invoice).filter(Invoice.id == invoice.id, Invoice.status == QUEUED).update({
        "status": ISSUED, "number": number, "financial_year": year, "sequence": sequence, "issued_at": now,
        "document_json": doc, "subtotal": doc["taxable_value"], "tax": taxes, "total": doc["total"],
        "last_error": None, "attempted_at": now,
    }, synchronize_session=False)
    db.commit()
    return done


def build_document(db: Session, invoice: Invoice, order: Order, seller: dict[str, str], number: str,
                   issued_local: datetime) -> dict[str, Any]:
    """Everything the invoice prints, as plain JSON (amounts in minor units). Frozen into ``document_json``.

    Raises:
        InvoiceProblem: the buyer's details don't allow an invoice, or an export has no LUT for this year.
    """
    india = order.currency == "inr"
    ba = customer_billing_service.account(db, order.owner_type, order.owner_id)
    address = dict(ba.address_json or {}) if ba else {}
    gstin = ba.tax_id if ba else None
    gaps = customer_billing_service.problems(address, gstin, india)
    if gaps:
        who = (order.snapshot_json.get("owner") or {}).get("name") or f"{order.owner_type} {order.owner_id}"
        raise InvoiceProblem(f"{who}'s billing details are incomplete: {', '.join(gaps)}. "
                             "Ask their owner or billing member to fill in Billing → Billing details in the console.")
    year = gst.financial_year(issued_local)
    if not india and (not seller.get("lut_arn") or seller.get("lut_financial_year") != year):
        raise InvoiceProblem(f"This is an export invoice (USD): add the LUT for {year} in Settings → Billing details.")

    snap = order.snapshot_json
    if india:
        rate = (snap.get("gst") or {}).get("rate_percent", pricing_service.gst_rate_percent())
        taxable, tax = pricing_service.gst_split(order.amount, rate)
        list_value = max(pricing_service.gst_split(order.list_amount, rate)[0], taxable)
        buyer_state = address["state_code"]
        if buyer_state == seller["state_code"]:
            supply = "intra"
            half = tax // 2
            state_tax = "UTGST" if buyer_state in gst.UTGST_CODES else "SGST"
            taxes = [{"name": "CGST", "rate": rate / 2, "amount": half},
                     {"name": state_tax, "rate": rate / 2, "amount": tax - half}]
        else:
            supply = "inter"
            taxes = [{"name": "IGST", "rate": rate, "amount": tax}]
        place = gst.state_label(buyer_state)
    else:
        taxable = order.amount
        list_value = max(order.list_amount, taxable)
        supply, buyer_state = "export", None
        taxes = [{"name": "IGST", "rate": 0, "amount": 0}]
        place = f"Outside India ({address['country_name']})"

    coupon = snap.get("coupon")
    discount = list_value - taxable
    payment = order.payment_json or {}
    paid_local = ensure_utc(order.paid_at or invoice.paid_at).astimezone(gst.IST)
    period = None
    if invoice.period_start and invoice.period_end:
        period = [ensure_utc(invoice.period_start).astimezone(gst.IST).date().isoformat(),
                  ensure_utc(invoice.period_end).astimezone(gst.IST).date().isoformat()]
    interval = {"month": "monthly", "quarter": "quarterly", "year": "yearly"}.get(order.interval, order.interval)
    return {
        "version": 1,
        "number": number,
        "financial_year": year,
        "issued_on": issued_local.date().isoformat(),
        "paid_on": paid_local.date().isoformat(),
        "currency": order.currency,
        "order_id": order.id,
        "seller": {key: seller.get(key, "") for key in (
            "legal_name", "trade_name", "address_line1", "address_line2", "city", "pin", "state_code", "gstin",
            "email", "sac_code", "signatory_name", "designation")}
        | {"state": gst.state_label(seller["state_code"])},
        "images": billing_details_service.current_image_ids(db),  # logo and signature versions it prints
        "buyer": {
            "name": address["name"], "line1": address["line1"], "line2": address.get("line2", ""),
            "city": address["city"], "postal_code": address.get("postal_code", ""),
            "state": gst.state_label(buyer_state) if buyer_state else address.get("region", ""),
            "country": "India" if india else address["country_name"],
            "gstin": gstin if india else None,
            "email": (snap.get("buyer") or {}).get("email") or "",
        },
        "supply": supply,
        "place_of_supply": place,
        "reverse_charge": False,
        "lines": [{
            "description": f"{snap['plan']['name']} plan ({interval})",
            "period": period,
            "sac": seller["sac_code"],
            "quantity": 1,
            "amount": list_value,
        }],
        "discount": {"label": f"Coupon {coupon['code']}" if coupon else "Discount", "amount": discount} if discount else None,
        "taxable_value": taxable,
        "taxes": taxes,
        "total": order.amount,
        "payment": {
            "method": _method_label(order.method),
            "reference": payment.get("transaction_id") or payment.get("payment_id") or "",
        },
        "export": {
            "endorsement": EXPORT_ENDORSEMENT, "lut_arn": seller["lut_arn"], "lut_financial_year": year,
            "purpose_code": seller.get("purpose_code", ""),
        } if not india else None,
    }


def _method_label(method: str | None) -> str:
    """How the payment is described on the invoice ("UPI", "PayPal", "Razorpay", or paid directly)."""
    from app.services import order_service
    if method == order_service.ADMIN_METHOD:
        return "Paid directly (recorded by us)"
    return order_service.method_label(method)


# --- Read models ---

def invoice_row(invoice: Invoice, *, admin: bool = False) -> dict[str, Any]:
    """One invoice for the console list (and, with ``admin``, the queue's error and age)."""
    paid = ensure_utc(invoice.paid_at) if invoice.paid_at else None
    row = {
        "id": invoice.id, "number": invoice.number, "status": invoice.status, "order_id": invoice.order_id,
        "currency": invoice.currency, "total": invoice.total,
        "issued_at": ensure_utc(invoice.issued_at).isoformat() if invoice.issued_at else None,
        "paid_at": paid.isoformat() if paid else None,
    }
    if admin:
        doc = invoice.document_json or {}
        row |= {
            "buyer": (doc.get("buyer") or {}).get("name"),
            "supply": doc.get("supply"),
            "tax": invoice.tax,
            "last_error": invoice.last_error,
            "attempted_at": ensure_utc(invoice.attempted_at).isoformat() if invoice.attempted_at else None,
            "late": invoice.status == QUEUED and paid is not None
                    and datetime.now(timezone.utc) - paid >= timedelta(days=LATE_AFTER_DAYS),
        }
    return row


def pdf(db: Session, invoice: Invoice) -> tuple[str, bytes]:
    """The file name and PDF of an issued invoice, rebuilt from its frozen document.

    Raises:
        VhealthError(409, "invoice_not_issued"): still in the queue (no number yet).
    """
    from app.core.errors import VhealthError
    from app.services import invoice_pdf
    if invoice.status != ISSUED or not invoice.document_json:
        raise VhealthError(409, "invoice_not_issued", "This invoice is still being prepared. Try again in a few minutes.")
    return f"{invoice.number.replace('/', '-')}.pdf", invoice_pdf.render(invoice.document_json, billing_details_service.images_for(db, invoice.document_json))


def sample_document(seller: dict[str, str]) -> dict[str, Any]:
    """A made-up invoice with the seller's current details, for the admin's "Preview invoice" (blank fields show as such).

    It is the only way to see the uploaded logo and signature, which are never sent to the browser.
    """
    now = gst.india_now()
    year = gst.financial_year(now)
    state = seller.get("state_code") or ""
    blank = {key: value or f"({billing_details_service.LABELS.get(key, key)} not set)" for key, value in seller.items()}
    blank["trade_name"] = seller.get("trade_name", "")
    blank["address_line2"] = seller.get("address_line2", "")
    rate = pricing_service.gst_rate_percent()
    taxable, tax = pricing_service.gst_split(235900, rate)
    return {
        "version": 1, "number": f"{seller.get('invoice_prefix') or 'XX'}/{year[2:4]}-{year[5:7]}/00000",
        "financial_year": year, "issued_on": now.date().isoformat(), "paid_on": now.date().isoformat(),
        "currency": "inr", "order_id": 0,
        "seller": blank | {"state": gst.state_label(state) if state else "(state not set)"},
        "buyer": {"name": "Sample Customer Private Limited (preview)", "line1": "1 Example Street", "line2": "",
                  "city": "Mumbai", "postal_code": "400001", "state": gst.state_label("27"), "country": "India",
                  "gstin": "27ABCDE1234F1Z0", "email": "billing@customer.example"},
        "supply": "inter", "place_of_supply": gst.state_label("27"), "reverse_charge": False,
        "lines": [{"description": "Growth plan (monthly) - PREVIEW, NOT A REAL INVOICE", "period": None,
                   "sac": blank["sac_code"], "quantity": 1, "amount": taxable}],
        "discount": None, "taxable_value": taxable, "taxes": [{"name": "IGST", "rate": rate, "amount": tax}],
        "total": 235900, "payment": {"method": "UPI", "reference": "PREVIEW"}, "export": None,
    }
