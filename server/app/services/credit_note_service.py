"""GST credit notes: refunds and corrections against issued invoices.

An issued invoice is never edited or deleted. When money goes back to a customer (a refund) or an
invoice overstated the amount, an admin issues a credit note against it (CGST Act s.34):

* **Own number series:** ``CREDIT_PREFIX/26-27/00001`` per financial year of the credit note, unique
  in the database like invoice numbers (Rule 46(b) applies to credit notes too, Rule 53).
* **Up to what's left:** the amount (tax included, in the invoice's currency) can't exceed the invoice
  total minus earlier credit notes.
* **Tax in proportion:** the GST part is the invoice's GST share of the amount, split over the same tax
  heads (CGST + SGST/UTGST, or IGST). A credit note for everything that's left takes exactly the GST
  that's left, so the credit notes never add up to more tax than the invoice had. Exports: IGST 0%.
* **Deadline:** no later than 30 November after the end of the invoice's financial year (s.34(2)).
* **Frozen:** ``document_json`` holds what the PDF prints, including the logo and signature versions; the
  PDF is rebuilt on download like invoices.

Refunding the money itself (UPI, PayPal, Razorpay) is done by the admin outside VHealth; the credit note
records it. It doesn't change the subscription.
"""
from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Any

from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core import gst
from app.core.errors import VhealthError
from app.core.security import ensure_utc
from app.models.billing import CreditNote, Invoice
from app.services import billing_details_service, invoice_service


def credited(db: Session, invoice_id: int) -> tuple[int, int]:
    """``(amount, tax)`` already credited against an invoice."""
    amount, tax = db.query(func.coalesce(func.sum(CreditNote.amount), 0), func.coalesce(func.sum(CreditNote.tax), 0)) \
        .filter(CreditNote.invoice_id == invoice_id).one()
    return int(amount), int(tax)


def deadline(financial_year: str) -> date:
    """The last day a credit note may be issued for an invoice of this financial year: 30 November after it ends."""
    return date(int(financial_year[:4]) + 1, 11, 30)


def issue(db: Session, invoice: Invoice, amount: int, reason: str, actor_id: int) -> CreditNote:
    """Issue a credit note for ``amount`` (minor units, tax included) against an issued invoice. Commits.

    Raises:
        VhealthError(409): ``invoice_not_issued``, ``billing_details_missing`` (seller details incomplete) or
            ``credit_note_too_late`` (past 30 November after the invoice's financial year).
        VhealthError(422): ``invalid_credit_amount`` (zero, negative or more than what's left).
    """
    if invoice.status != invoice_service.ISSUED or not invoice.document_json:
        raise VhealthError(409, "invoice_not_issued", "Only an issued invoice can have a credit note")
    missing = billing_details_service.missing(db)
    if missing:
        raise VhealthError(409, "billing_details_missing", f"Fill in the billing details first: {', '.join(missing)}",
                           details={"missing": missing})
    now = datetime.now(timezone.utc)
    today = now.astimezone(gst.IST).date()
    last_day = deadline(invoice.financial_year)
    if today > last_day:
        raise VhealthError(409, "credit_note_too_late",
                           f"Credit notes for {invoice.financial_year} invoices had to be issued by {last_day:%d %b %Y} (CGST Act s.34)")
    done_amount, done_tax = credited(db, invoice.id)
    left = invoice.total - done_amount
    if not 0 < amount <= left:
        raise VhealthError(422, "invalid_credit_amount",
                           f"The amount must be more than 0 and at most what's left on the invoice ({left / 100:.2f})",
                           details={"left": left})
    tax_left = invoice.tax - done_tax
    tax = tax_left if amount == left else min(round(amount * invoice.tax / invoice.total), tax_left)

    inv_doc = invoice.document_json
    taxes = []
    for head in inv_doc["taxes"]:
        taxes.append({"name": head["name"], "rate": head["rate"], "amount": 0})
    if len(taxes) == 2:
        taxes[0]["amount"] = tax // 2
        taxes[1]["amount"] = tax - tax // 2
    else:
        taxes[0]["amount"] = tax
    seller = billing_details_service.get_details(db)
    year = gst.financial_year(now)
    sequence = (db.query(CreditNote.sequence).filter(CreditNote.financial_year == year)
                .order_by(CreditNote.sequence.desc()).limit(1).scalar() or 0) + 1
    number = f"{seller['credit_note_prefix']}/{year[2:4]}-{year[5:7]}/{sequence:05d}"
    line = inv_doc["lines"][0]
    doc = {
        **{k: inv_doc[k] for k in ("currency", "order_id", "buyer", "supply", "place_of_supply", "reverse_charge", "export")},
        "version": 1,
        "kind": "credit_note",
        "number": number,
        "financial_year": year,
        "issued_on": today.isoformat(),
        "invoice": {"id": invoice.id, "number": invoice.number, "issued_on": inv_doc["issued_on"]},
        "reason": reason,
        "seller": {key: seller.get(key, "") for key in inv_doc["seller"] if key != "state"}
        | {"state": gst.state_label(seller["state_code"])},
        "images": billing_details_service.current_image_ids(db),
        "lines": [{**line, "amount": amount - tax}],
        "discount": None,
        "taxable_value": amount - tax,
        "taxes": taxes,
        "total": amount,
        "payment": None,
    }
    note = CreditNote(
        invoice_id=invoice.id, provider=invoice.provider, amount=amount, tax=tax, currency=invoice.currency,
        reason=reason, issued_at=now, number=number, financial_year=year, sequence=sequence, document_json=doc,
        created_by_user_id=actor_id,
    )
    db.add(note)
    billing_details_service.mark_used(db, doc["images"])
    try:
        db.commit()
    except IntegrityError as exc:  # two credit notes issued at the same moment took the same number
        db.rollback()
        raise VhealthError(409, "credit_note_busy", "Another credit note was issued at the same moment. Try again.") from exc
    db.refresh(note)
    return note


def note_row(note: CreditNote) -> dict[str, Any]:
    """A credit note for lists (admin and console)."""
    return {
        "id": note.id, "number": note.number, "invoice_id": note.invoice_id, "currency": note.currency,
        "total": note.amount, "tax": note.tax, "reason": note.reason,
        "invoice_number": ((note.document_json or {}).get("invoice") or {}).get("number"),
        "buyer": ((note.document_json or {}).get("buyer") or {}).get("name"),
        "issued_at": ensure_utc(note.issued_at).isoformat() if note.issued_at else None,
    }


def pdf(db: Session, note: CreditNote) -> tuple[str, bytes]:
    """The file name and PDF of a credit note, rebuilt from its frozen document and the images it was issued with."""
    from app.services import invoice_pdf
    doc = note.document_json
    return f"{note.number.replace('/', '-')}.pdf", invoice_pdf.render(doc, billing_details_service.images_for(db, doc))
