"""Draw an issued invoice as a one-page A4 PDF from its frozen ``document_json``.

The layout follows a familiar SaaS receipt (title and logo on top, seller and buyer side by side, one
"amount paid on date" line, the line items, totals), plus what GST needs: GSTINs, SAC, place of supply,
taxable value, each tax with its rate, the reverse-charge line, the export endorsement and LUT, and the
signature block (CGST Rule 46).

Reproducible: the same document and images give byte-identical PDFs (``invariant=1`` fixes the
creation date and file ID). The logo and signature are the versions the document was issued with
(``billing_details_service.images_for``), so a download always looks as it did when it was issued.

Fonts are the PDF standard Helvetica family (nothing to bundle). It can't print "₹", so rupee amounts
read "INR 2,359.00" with Indian digit grouping; text fields are checked to be printable when entered
(customer_billing_service.unprintable).
"""
from __future__ import annotations

import io
from datetime import date
from typing import Any

from reportlab.lib.colors import HexColor
from reportlab.lib.pagesizes import A4
from reportlab.lib.utils import ImageReader, simpleSplit
from reportlab.pdfgen.canvas import Canvas


INK, MUTED, RULE = HexColor("#1a1a1a"), HexColor("#6b6b6b"), HexColor("#d9d9d9")
REGULAR, BOLD = "Helvetica", "Helvetica-Bold"
MARGIN = 48
MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
          "November", "December")


def money(minor: int, currency: str) -> str:
    """``(235900, "inr") -> "INR 2,359.00"`` (Indian grouping: 1,23,456.00); ``(2000, "usd") -> "$20.00"``."""
    sign = "-" if minor < 0 else ""  # U+2212 is not in the Helvetica (cp1252) set
    whole, paise = divmod(abs(minor), 100)
    if currency != "inr":
        return f"{sign}${whole:,}.{paise:02d}"
    digits = str(whole)
    head, tail = digits[:-3], digits[-3:]
    groups = []
    while len(head) > 2:
        groups.insert(0, head[-2:])
        head = head[:-2]
    grouped = ",".join(([head] if head else []) + groups + [tail])
    return f"{sign}INR {grouped}.{paise:02d}"


def long_date(iso: str) -> str:
    """``"2026-12-01" -> "1 December 2026"`` (no locale involved)."""
    d = date.fromisoformat(iso)
    return f"{d.day} {MONTHS[d.month - 1]} {d.year}"


def short_date(iso: str) -> str:
    """``"2026-12-01" -> "1 Dec 2026"``."""
    d = date.fromisoformat(iso)
    return f"{d.day} {MONTHS[d.month - 1][:3]} {d.year}"


def _rate(value: float) -> str:
    """9.0 -> "9%", 2.5 -> "2.5%"."""
    return f"{value:g}%"


def render(doc: dict[str, Any], images: dict[str, bytes | None]) -> bytes:
    """The PDF for one issued invoice document, or a credit note (``kind: "credit_note"``).

    ``images`` holds the logo and signature PNGs the document was issued with (None draws none).
    """
    cur = doc["currency"]
    seller, buyer = doc["seller"], doc["buyer"]
    credit = doc.get("kind") == "credit_note"
    title = "Credit Note" if credit else "Tax Invoice"
    headline = f"{money(doc['total'], cur)} {'credited on ' + long_date(doc['issued_on']) if credit else 'paid on ' + long_date(doc['paid_on'])}"
    width, height = A4
    buf = io.BytesIO()
    c = Canvas(buf, pagesize=A4, invariant=1, pageCompression=1)
    c.setTitle(f"{title} {doc['number']}")
    c.setAuthor(seller["trade_name"] or seller["legal_name"])
    c.setSubject(f"{title} {doc['number']}")
    c.setCreator("VHealth")
    right = width - MARGIN

    def text(x: float, y: float, value: str, *, size: float = 9, bold: bool = False, color=INK, align: str = "left") -> None:
        c.setFont(BOLD if bold else REGULAR, size)
        c.setFillColor(color)
        {"left": c.drawString, "right": c.drawRightString}[align](x, y, value)

    def block(x: float, y: float, lines: list[str], col_width: float, *, size: float = 9, first_bold: bool = True) -> float:
        """Draw wrapped lines from ``y`` down; returns the y below the block."""
        for i, line in enumerate(lines):
            font = BOLD if first_bold and i == 0 else REGULAR
            for part in simpleSplit(line, font, size, col_width):
                text(x, y, part, size=size, bold=font == BOLD)
                y -= size + 3.5
        return y

    # Title and logo
    y = height - MARGIN - 20
    text(MARGIN, y, title, size=22, bold=True)
    logo = images.get("logo")
    if logo is not None:
        c.drawImage(ImageReader(io.BytesIO(logo)), right - 150, height - MARGIN - 50, width=150, height=50,
                    preserveAspectRatio=True, anchor="ne", mask="auto")
    else:
        text(right, y, seller["trade_name"] or seller["legal_name"], size=14, bold=True, align="right")

    # Number and dates
    y -= 30
    if credit:
        inv = doc["invoice"]
        facts = [("Credit note number", doc["number"]), ("Date of issue", long_date(doc["issued_on"])),
                 ("Against invoice", f"{inv['number']} dated {long_date(inv['issued_on'])}"), ("Reason", doc["reason"])]
    else:
        facts = [("Invoice number", doc["number"]), ("Date of issue", long_date(doc["issued_on"])),
                 ("Date paid", long_date(doc["paid_on"])), ("Order", f"#{doc['order_id']}")]
    for i, (label, value) in enumerate(facts):
        text(MARGIN, y, label, color=MUTED)
        y = block(MARGIN + 95, y, [value], 260, first_bold=i == 0) - 0.5  # 13 pt per line; long reasons wrap

    # Seller, buyer, supply
    y -= 14
    col = (right - MARGIN - 24) / 3
    seller_lines = [seller["trade_name"] or seller["legal_name"]]
    if seller["trade_name"]:
        seller_lines.append(seller["legal_name"])
    seller_lines += [seller["address_line1"], seller["address_line2"], f"{seller['city']} {seller['pin']}",
                     f"{seller['state']}, India", seller["email"], f"GSTIN {seller['gstin']}"]
    buyer_lines = [buyer["name"], buyer["line1"], buyer["line2"],
                   " ".join(v for v in (buyer["city"], buyer["postal_code"]) if v),
                   ", ".join(v for v in (buyer["state"], buyer["country"]) if v), buyer["email"]]
    if buyer.get("gstin"):
        buyer_lines.append(f"GSTIN {buyer['gstin']}")
    supply_lines = ["Place of supply", doc["place_of_supply"], "",
                    "Tax payable on reverse charge: " + ("Yes" if doc["reverse_charge"] else "No")]
    if doc["export"]:
        supply_lines += ["", "Export of services under LUT"]
    text(MARGIN, y, "From", color=MUTED)
    text(MARGIN + col + 12, y, "Bill to", color=MUTED)
    y -= 13
    bottoms = [
        block(MARGIN, y, [v for v in seller_lines if v], col),
        block(MARGIN + col + 12, y, [v for v in buyer_lines if v], col),
        block(MARGIN + 2 * (col + 12), y, supply_lines, col),
    ]
    y = min(bottoms) - 16

    # The headline
    text(MARGIN, y, headline, size=15, bold=True)
    y -= 28

    # Line items
    cols = (MARGIN, right - 190, right - 110, right)  # description, SAC, qty, amount
    text(cols[0], y, "Description", size=8, color=MUTED)
    text(cols[1], y, "SAC", size=8, color=MUTED)
    text(cols[2], y, "Qty", size=8, color=MUTED)
    text(cols[3], y, "Amount", size=8, color=MUTED, align="right")
    y -= 6
    c.setStrokeColor(RULE)
    c.line(MARGIN, y, right, y)
    y -= 14
    for line in doc["lines"]:
        text(cols[0], y, line["description"])
        text(cols[1], y, line["sac"])
        text(cols[2], y, str(line["quantity"]))
        text(cols[3], y, money(line["amount"], cur), align="right")
        if line.get("period"):
            y -= 12
            text(cols[0], y, f"{short_date(line['period'][0])} – {short_date(line['period'][1])}", size=8, color=MUTED)
        y -= 10
    c.line(MARGIN, y, right, y)
    y -= 16

    # Totals
    rows: list[tuple[str, int, bool]] = [("Subtotal", sum(line["amount"] for line in doc["lines"]), False)]
    if doc["discount"]:
        rows.append((doc["discount"]["label"], -doc["discount"]["amount"], False))
    rows.append(("Taxable value", doc["taxable_value"], False))
    rows += [(f"{t['name']} {_rate(t['rate'])}", t["amount"], False) for t in doc["taxes"]]
    rows += [("Total credited", doc["total"], True)] if credit else [("Total", doc["total"], True), ("Amount paid", doc["total"], True)]
    label_x = right - 230
    for label, amount, bold in rows:
        if label.startswith("Total"):
            c.line(label_x, y + 9, right, y + 9)
        text(label_x, y, label, bold=bold)
        text(right, y, money(amount, cur), bold=bold, align="right")
        y -= 14

    # Payment and export notes
    y -= 8
    pay = doc["payment"]
    if pay:
        text(MARGIN, y, f"Paid by {pay['method']}" + (f" · Reference {pay['reference']}" if pay["reference"] else ""), color=MUTED)
        y -= 14
    if doc["export"]:
        exp = doc["export"]
        y = block(MARGIN, y, [exp["endorsement"]], right - MARGIN, size=8)
        notes = [f"LUT ARN {exp['lut_arn']} (financial year {exp['lut_financial_year']})"]
        if exp["purpose_code"]:
            notes.append(f"Purpose code {exp['purpose_code']}")
        notes.append("All amounts are in US dollars (USD).")
        y = block(MARGIN, y, notes, right - MARGIN, size=8, first_bold=False)

    # Signature block, bottom right
    sig_top = max(y - 20, 150)
    text(right, sig_top, f"For {seller['trade_name'] or seller['legal_name']}", align="right")
    signature = images.get("signature")
    if signature is not None:
        c.drawImage(ImageReader(io.BytesIO(signature)), right - 160, sig_top - 62, width=160, height=52,
                    preserveAspectRatio=True, anchor="se", mask="auto")
    text(right, sig_top - 74, f"{seller['signatory_name']}, {seller['designation']}", bold=True, align="right")
    text(right, sig_top - 86, "Authorised signatory", size=8, color=MUTED, align="right")

    # Footer
    c.setStrokeColor(RULE)
    c.line(MARGIN, 52, right, 52)
    text(MARGIN, 40, f"{doc['number']} · {headline}", size=8, color=MUTED)
    text(right, 40, "Page 1 of 1", size=8, color=MUTED, align="right")
    # shortcut: one page only; an invoice has one line item today. Add page breaks if line items grow (overages).
    c.showPage()
    c.save()
    return buf.getvalue()
