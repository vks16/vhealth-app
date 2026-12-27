"""Monthly GSTR-1 export: every invoice and credit note issued in a month as one CSV for the CA.

One row per document, with the GSTR-1 table it belongs in (``section``):

* ``B2B``: invoices to buyers with a GSTIN; their credit notes are ``CDNR``.
* ``B2CL``: inter-state invoices to buyers without a GSTIN above :data:`B2CL_LIMIT` (₹1 lakh, invoice
  value); their credit notes are ``CDNUR``.
* ``B2CS``: all other invoices to buyers without a GSTIN; the return reports them summed by place of
  supply and rate, and their credit notes reduce those sums (also ``B2CS``, as document type "Credit note").
* ``EXP``: exports under LUT without payment of tax (export type ``WOPAY``), in USD; their credit notes
  are ``CDNUR``. The app never converts: the CA uses the FIRA rate.

The month is by issue date in India time. Amounts are in major units of the document's currency;
credit notes carry positive amounts (the document type says they reduce tax).
"""
from __future__ import annotations

import csv
import io
from datetime import datetime, timezone
from typing import Any

from sqlalchemy.orm import Session

from app.core import gst
from app.models.billing import CreditNote, Invoice

B2CL_LIMIT = 100_000_00  # ₹1,00,000 in paise (Notification 12/2024-CT, from 1 August 2024)
COLUMNS = [
    "section", "document_type", "number", "date", "buyer_name", "buyer_gstin", "place_of_supply", "supply",
    "export_type", "currency", "document_value", "taxable_value", "rate", "igst", "cgst", "sgst_utgst",
    "original_invoice_number", "original_invoice_date", "reason",
]


def _section(doc: dict[str, Any], invoice_doc: dict[str, Any], credit: bool) -> str:
    """The GSTR-1 table for a document (``invoice_doc`` is the invoice itself, or the one a credit note is against)."""
    if invoice_doc["supply"] == "export":
        return "CDNUR" if credit else "EXP"
    if invoice_doc["buyer"].get("gstin"):
        return "CDNR" if credit else "B2B"
    large = invoice_doc["supply"] == "inter" and invoice_doc["total"] > B2CL_LIMIT
    if large:
        return "CDNUR" if credit else "B2CL"
    return "B2CS"


def _amount(minor: int) -> str:
    return f"{minor / 100:.2f}"


def _row(doc: dict[str, Any], invoice_doc: dict[str, Any], credit: bool) -> dict[str, str]:
    taxes = {t["name"]: t for t in doc["taxes"]}
    pos = "" if doc["supply"] == "export" else doc["place_of_supply"]
    if pos:  # "Maharashtra (27)" -> "27-Maharashtra", as the GST offline tool writes it
        name, code = pos.rsplit(" (", 1)
        pos = f"{code.rstrip(')')}-{name}"
    return {
        "section": _section(doc, invoice_doc, credit),
        "document_type": "Credit note" if credit else "Invoice",
        "number": doc["number"],
        "date": datetime.fromisoformat(doc["issued_on"]).strftime("%d-%m-%Y"),
        "buyer_name": doc["buyer"]["name"],
        "buyer_gstin": doc["buyer"].get("gstin") or "",
        "place_of_supply": pos,
        "supply": doc["supply"],
        "export_type": "WOPAY" if doc["supply"] == "export" else "",
        "currency": doc["currency"].upper(),
        "document_value": _amount(doc["total"]),
        "taxable_value": _amount(doc["taxable_value"]),
        "rate": f"{sum(t['rate'] for t in doc['taxes']):g}",
        "igst": _amount(taxes["IGST"]["amount"]) if "IGST" in taxes else "0.00",
        "cgst": _amount(taxes["CGST"]["amount"]) if "CGST" in taxes else "0.00",
        "sgst_utgst": _amount((taxes.get("SGST") or taxes.get("UTGST") or {"amount": 0})["amount"]),
        "original_invoice_number": doc["invoice"]["number"] if credit else "",
        "original_invoice_date": datetime.fromisoformat(doc["invoice"]["issued_on"]).strftime("%d-%m-%Y") if credit else "",
        "reason": doc.get("reason") or "",
    }


def export_csv(db: Session, month: str) -> str:
    """The CSV for ``month`` (``"2026-12"``): invoices then credit notes issued that month (IST), by number."""
    year, mon = int(month[:4]), int(month[5:7])
    # Compared in UTC: SQLite keeps the stored UTC wall time and drops a parameter's zone.
    start = datetime(year, mon, 1, tzinfo=gst.IST).astimezone(timezone.utc)
    end = datetime(year + (mon == 12), mon % 12 + 1, 1, tzinfo=gst.IST).astimezone(timezone.utc)
    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=COLUMNS)
    writer.writeheader()
    invoices = db.query(Invoice).filter(Invoice.status == "issued", Invoice.issued_at >= start, Invoice.issued_at < end) \
        .order_by(Invoice.financial_year, Invoice.sequence).all()
    for inv in invoices:
        writer.writerow(_row(inv.document_json, inv.document_json, credit=False))
    notes = db.query(CreditNote).filter(CreditNote.issued_at >= start, CreditNote.issued_at < end) \
        .order_by(CreditNote.financial_year, CreditNote.sequence).all()
    originals = {i.id: i.document_json for i in db.query(Invoice).filter(Invoice.id.in_([n.invoice_id for n in notes]))} if notes else {}
    for note in notes:
        writer.writerow(_row(note.document_json, originals[note.invoice_id], credit=True))
    return out.getvalue()
