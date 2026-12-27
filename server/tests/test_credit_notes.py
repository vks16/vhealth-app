"""Credit notes and the monthly GSTR-1 export."""
from __future__ import annotations

import csv
import io

from app.core import gst
from app.models.billing import CreditNote, Invoice
from app.services import gstr1_service
from app.worker import job_issue_invoices
from tests.conftest import fill_billing_details
from tests.test_invoices import ADMIN, _buy, _console, _ready
from tests.test_orders import _org, _plan, admin  # noqa: F401 (admin is a fixture)


def _issued(client, db_session, admin, email, country="IN", method="upi", amount="2499", **details):
    """An organization with one issued invoice; returns (org_id, headers, invoice)."""
    org_id, h = _org(client, email, country=country)
    if details:
        fill_billing_details(client, org_id, h, country, **details)
    order_id = _buy(client, admin, org_id, h, method=method, amount=amount)
    job_issue_invoices(db_session)
    db_session.expire_all()
    return org_id, h, db_session.query(Invoice).filter(Invoice.order_id == order_id).one()


def test_credit_notes_cap_split_tax_and_have_their_own_numbers(client, db_session, admin):
    _plan(db_session)
    _ready(client, admin)  # seller in Jharkhand (20)
    org_id, h, invoice = _issued(client, db_session, admin, "refund@example.com", state_code="20", city="Ranchi",
                                 postal_code="834001")
    url = f"{ADMIN}/invoices/{invoice.id}/credit-notes"
    assert client.post(url, headers=admin, json={"amount": 249901, "reason": "Too much"}).json()["error"]["code"] == "invalid_credit_amount"

    first = client.post(url, headers=admin, json={"amount": 100000, "reason": "Refund for  downtime"})
    assert first.status_code == 201, first.text
    year = gst.financial_year(gst.india_now())
    assert first.json()["number"] == f"VHCN/{year[2:4]}-{year[5:7]}/00001" and first.json()["reason"] == "Refund for downtime"
    rest = client.post(url, headers=admin, json={"amount": 149900, "reason": "Plan canceled, rest refunded"}).json()
    assert rest["number"].endswith("/00002")
    assert client.post(url, headers=admin, json={"amount": 1, "reason": "More"}).status_code == 422  # nothing left

    db_session.expire_all()
    notes = db_session.query(CreditNote).order_by(CreditNote.id).all()
    assert sum(n.amount for n in notes) == invoice.total and sum(n.tax for n in notes) == invoice.tax  # exact, no rounding drift
    doc = notes[0].document_json
    assert doc["kind"] == "credit_note" and doc["invoice"]["number"] == invoice.number
    assert [t["name"] for t in doc["taxes"]] == ["CGST", "SGST"] and doc["total"] == 100000
    assert doc["taxable_value"] + sum(t["amount"] for t in doc["taxes"]) == 100000
    assert notes[0].tax == round(100000 * invoice.tax / invoice.total)

    # The customer sees them under the invoice and downloads them; other organizations can't.
    listed = client.get(f"{_console(org_id)}/invoices", headers=h).json()
    assert [n["number"] for n in listed[0]["credit_notes"]] == [first.json()["number"], rest["number"]]
    pdf = client.get(f"{_console(org_id)}/credit-notes/{first.json()['id']}/pdf", headers=h)
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")
    assert client.get(f"{ADMIN}/credit-notes/{first.json()['id']}/pdf", headers=admin).content == pdf.content
    other, other_h = _org(client, "other@example.com")
    assert client.get(f"{_console(other)}/credit-notes/{first.json()['id']}/pdf", headers=other_h).status_code == 404
    assert client.get(f"{ADMIN}/credit-notes", headers=admin).json()["total"] == 2
    issued = client.get(f"{ADMIN}/invoices?status=issued", headers=admin).json()["items"]
    assert issued[0]["credited"] == invoice.total
    actions = [e["action"] for e in client.get("/api/v1/platform/system/audit?limit=5", headers=admin).json()["items"]]
    assert "credit_note_issued" in actions


def test_credit_notes_only_for_issued_invoices_and_before_the_deadline(client, db_session, admin):
    _plan(db_session)
    org_id, h = _org(client, "late@example.com")
    order_id = _buy(client, admin, org_id, h)  # seller details incomplete: stays queued
    queued = db_session.query(Invoice).filter(Invoice.order_id == order_id).one()
    resp = client.post(f"{ADMIN}/invoices/{queued.id}/credit-notes", headers=admin, json={"amount": 100, "reason": "Refund"})
    assert resp.status_code == 409 and resp.json()["error"]["code"] == "invoice_not_issued"

    _ready(client, admin)
    job_issue_invoices(db_session)
    db_session.expire_all()
    invoice = db_session.get(Invoice, queued.id)
    invoice.financial_year = "2024-25"  # pretend it's an old invoice: credit notes were due by 30 Nov 2025
    db_session.commit()
    late = client.post(f"{ADMIN}/invoices/{invoice.id}/credit-notes", headers=admin, json={"amount": 100, "reason": "Refund"})
    assert late.status_code == 409 and late.json()["error"]["code"] == "credit_note_too_late"


def test_gstr1_csv_puts_each_document_in_its_section(client, db_session, admin):
    _plan(db_session)
    _ready(client, admin)
    _, _, b2b = _issued(client, db_session, admin, "b2b@example.com", gstin="27ABCDE1234F1Z0")
    _, _, b2cs = _issued(client, db_session, admin, "b2cs@example.com")
    _, _, export = _issued(client, db_session, admin, "exp@example.com", country="US", method="paypal", amount="29.00")
    client.post(f"{ADMIN}/invoices/{b2b.id}/credit-notes", headers=admin, json={"amount": 50000, "reason": "Refund"})
    client.post(f"{ADMIN}/invoices/{export.id}/credit-notes", headers=admin, json={"amount": 900, "reason": "Refund"})

    month = gst.india_now().strftime("%Y-%m")
    resp = client.get(f"{ADMIN}/gstr1.csv?month={month}", headers=admin)
    assert resp.status_code == 200 and resp.headers["content-type"].startswith("text/csv")
    assert f'gstr1-{month}.csv' in resp.headers["content-disposition"]
    rows = list(csv.DictReader(io.StringIO(resp.text)))
    by_number = {r["number"]: r for r in rows}
    assert [r["section"] for r in rows] == ["B2B", "B2CS", "EXP", "CDNR", "CDNUR"]
    assert by_number[b2b.number]["buyer_gstin"] == "27ABCDE1234F1Z0" and by_number[b2b.number]["place_of_supply"] == "27-Maharashtra"
    assert by_number[b2b.number]["igst"] == f"{b2b.tax / 100:.2f}" and by_number[b2b.number]["rate"] == "18"
    assert by_number[b2cs.number]["document_value"] == "2499.00"
    assert by_number[export.number]["currency"] == "USD" and by_number[export.number]["export_type"] == "WOPAY"
    assert rows[3]["original_invoice_number"] == b2b.number and rows[3]["document_type"] == "Credit note"
    assert client.get(f"{ADMIN}/gstr1.csv?month=2026-13", headers=admin).status_code == 422
    empty = client.get(f"{ADMIN}/gstr1.csv?month=2020-01", headers=admin).text.strip().splitlines()
    assert empty == [",".join(gstr1_service.COLUMNS)]


def test_large_interstate_sales_without_a_gstin_are_b2cl():
    doc = {"supply": "inter", "buyer": {"gstin": None}, "total": gstr1_service.B2CL_LIMIT + 1}
    assert gstr1_service._section(doc, doc, credit=False) == "B2CL"
    assert gstr1_service._section(doc, doc, credit=True) == "CDNUR"
    assert gstr1_service._section(doc, {**doc, "total": gstr1_service.B2CL_LIMIT}, credit=False) == "B2CS"
    assert gstr1_service._section(doc, {**doc, "supply": "intra"}, credit=True) == "B2CS"
