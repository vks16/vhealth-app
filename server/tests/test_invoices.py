"""GST invoices: customers' billing details before paying, the queue filled by every paid
order, issuing by the worker or "Run now" (numbering, tax split, exports under LUT), errors kept for the
admin, and reproducible PDF downloads."""
from __future__ import annotations

from app.core import gst
from app.models.billing import Invoice, Order, SellerImage
from app.worker import job_issue_invoices
from tests.conftest import BUYER_IN, fill_billing_details
from tests.test_billing_details import SELLER, make_ready, png
from tests.test_orders import _checkout, _coupon, _org, _paid, _plan, admin  # noqa: F401 (admin is a fixture)

ADMIN = "/api/v1/platform/billing"


def _console(org_id: int) -> str:
    return f"/api/v1/developer/organizations/{org_id}/billing"


def _buy(client, admin, org_id, h, method="upi", amount="2499") -> int:
    """Checkout, report the payment and have it approved; returns the order id."""
    order_id = _checkout(client, org_id, h).json()["order_id"]
    assert _paid(client, org_id, h, order_id, method=method, amount=amount).status_code == 200
    assert client.post(f"{ADMIN}/orders/{order_id}/approve", headers=admin, json={}).status_code == 200
    return order_id


def _ready(client, admin) -> None:
    """Complete seller details, with this year's LUT (the admin fixture switches PayPal on, so exports need it)."""
    make_ready(client, admin)
    year = gst.financial_year(gst.india_now())
    assert client.put(f"{ADMIN}/seller", headers=admin, json={
        **SELLER, "lut_arn": "AD2003260012345", "lut_financial_year": year}).status_code == 200


def _numbered(seq: int) -> str:
    year = gst.financial_year(gst.india_now())
    return f"VH/{year[2:4]}-{year[5:7]}/{seq:05d}"


def test_paying_needs_billing_details(client, db_session, admin):
    _plan(db_session)
    org_id, h = _org(client, "nodetails@example.com")
    url = f"{_console(org_id)}/details"
    client.put(url, headers=h, json={})  # clear what the helper filled in
    view = client.get(url, headers=h).json()
    assert view["country"] == "IN" and view["missing"] == ["Name on invoices", "Address", "City", "PIN / postal code", "State"]

    order_id = _checkout(client, org_id, h).json()["order_id"]
    assert client.get(f"{_console(org_id)}/orders/{order_id}", headers=h).json()["billing_missing"] == view["missing"]
    refused = _paid(client, org_id, h, order_id)
    assert refused.status_code == 409 and refused.json()["error"]["code"] == "billing_details_required"

    bad = client.put(url, headers=h, json={**BUYER_IN, "name": "名前 Labs", "postal_code": "12",
                                           "gstin": "29ABCDE1234F1Z" + gst.gstin_check_char("29ABCDE1234F1Z")})
    fields = bad.json()["error"]["details"]["fields"]
    assert bad.status_code == 422 and set(fields) == {"name", "postal_code", "gstin"}
    assert "English letters" in fields["name"] and "Karnataka (29)" in fields["gstin"]

    saved = fill_billing_details(client, org_id, h, gstin="27abcde1234f1z0")
    assert saved["missing"] == [] and saved["details"]["gstin"] == "27ABCDE1234F1Z0"
    assert _paid(client, org_id, h, order_id).status_code == 200


def test_paid_orders_are_queued_then_issued_with_gst(client, db_session, admin):
    _plan(db_session)
    _ready(client, admin)  # seller in Jharkhand (20)
    pune, pune_h = _org(client, "pune@example.com")  # Maharashtra: another state, IGST
    ranchi, ranchi_h = _org(client, "ranchi@example.com")
    fill_billing_details(client, ranchi, ranchi_h, state_code="20", city="Ranchi", postal_code="834001")

    first = _buy(client, admin, pune, pune_h)
    listed = client.get(f"{_console(pune)}/invoices", headers=pune_h).json()
    assert [(i["status"], i["number"], i["total"]) for i in listed] == [("queued", None, 249900)]
    early = client.get(f"{_console(pune)}/invoices/{listed[0]['id']}/pdf", headers=pune_h)
    assert early.status_code == 409 and early.json()["error"]["code"] == "invoice_not_issued"

    assert job_issue_invoices(db_session) == 1
    second = _buy(client, admin, ranchi, ranchi_h)
    assert job_issue_invoices(db_session) == 1

    db_session.expire_all()
    inv = {i.order_id: i for i in db_session.query(Invoice)}
    assert inv[first].number == _numbered(1) and inv[second].number == _numbered(2)
    doc = inv[first].document_json
    assert doc["supply"] == "inter" and doc["place_of_supply"] == "Maharashtra (27)"
    assert [t["name"] for t in doc["taxes"]] == ["IGST"] and doc["taxable_value"] + doc["taxes"][0]["amount"] == 249900
    assert doc["seller"]["gstin"] == SELLER["gstin"] and doc["buyer"]["name"] == BUYER_IN["name"] and doc["export"] is None
    same_state = inv[second].document_json
    assert same_state["supply"] == "intra" and [t["name"] for t in same_state["taxes"]] == ["CGST", "SGST"]
    assert sum(t["amount"] for t in same_state["taxes"]) == inv[second].tax and inv[second].subtotal + inv[second].tax == 249900

    # The customer downloads it; the PDF is rebuilt each time, identically.
    url = f"{_console(pune)}/invoices/{inv[first].id}/pdf"
    pdf = client.get(url, headers=pune_h)
    assert pdf.status_code == 200 and pdf.headers["content-type"] == "application/pdf"
    assert pdf.content.startswith(b"%PDF") and f'filename="{_numbered(1).replace("/", "-")}.pdf"' in pdf.headers["content-disposition"]
    assert client.get(url, headers=pune_h).content == pdf.content
    assert client.get(f"{_console(ranchi)}/invoices/{inv[first].id}/pdf", headers=ranchi_h).status_code == 404
    assert client.get(f"{ADMIN}/invoices/{inv[first].id}/pdf", headers=admin).content == pdf.content

    issued = client.get(f"{ADMIN}/invoices?status=issued", headers=admin).json()
    assert issued["counts"] == {"queued": 0, "failing": 0, "issued": 2} and issued["missing"] == []
    assert [i["number"] for i in issued["items"]] == [_numbered(2), _numbered(1)]


def test_issued_invoices_keep_the_logo_and_signature_they_were_issued_with(client, db_session, admin):
    _plan(db_session)
    _ready(client, admin)
    org_id, h = _org(client, "frozen@example.com")
    first = _buy(client, admin, org_id, h)
    job_issue_invoices(db_session)
    db_session.expire_all()
    old_invoice = db_session.query(Invoice).filter(Invoice.order_id == first).one()
    old_sig = old_invoice.document_json["images"]["signature"]
    url = f"{_console(org_id)}/invoices/{old_invoice.id}/pdf"
    before = client.get(url, headers=h).content
    from app.services import invoice_pdf
    assert invoice_pdf.render(old_invoice.document_json, {"logo": None, "signature": None}) != before  # it is drawn

    # A new signature: the old version stays (hidden) for the old invoice, which downloads unchanged.
    sig = f"{ADMIN}/seller/images/signature"
    client.put(sig, headers=admin, files={"file": ("new.png", png((60, 20), (200, 0, 0)), "image/png")})
    assert client.get(url, headers=h).content == before
    # An unused version is deleted outright when replaced.
    client.put(sig, headers=admin, files={"file": ("newer.png", png((60, 20), (0, 0, 200)), "image/png")})
    db_session.expire_all()
    rows = {r.id: r for r in db_session.query(SellerImage).filter(SellerImage.kind == "signature")}
    assert len(rows) == 2 and rows[old_sig].used and not rows[old_sig].current

    second = _buy(client, admin, org_id, h)
    job_issue_invoices(db_session)
    db_session.expire_all()
    new_doc = db_session.query(Invoice).filter(Invoice.order_id == second).one().document_json
    assert new_doc["images"]["signature"] not in (old_sig, None)
    # Deleting the signature: invoices already issued still print theirs.
    client.delete(sig, headers=admin)
    assert client.get(url, headers=h).content == before
    db_session.expire_all()
    assert db_session.query(SellerImage).filter(SellerImage.kind == "signature", SellerImage.current.is_(True)).count() == 0
    assert "Signature image" in client.get(f"{ADMIN}/seller", headers=admin).json()["missing"]


def test_queue_waits_for_seller_details_and_keeps_errors(client, db_session, admin):
    _plan(db_session)
    org_id, h = _org(client, "waits@example.com")
    order_id = _buy(client, admin, org_id, h)
    assert job_issue_invoices(db_session) == 0  # seller details incomplete: nothing attempted
    queue = client.get(f"{ADMIN}/invoices?status=queued", headers=admin).json()
    assert queue["counts"]["queued"] == 1 and "GSTIN" in queue["missing"] and queue["items"][0]["last_error"] is None
    assert client.post(f"{ADMIN}/invoices/run-queue", headers=admin).json()["missing"] == queue["missing"]

    # A buyer without an address (an admin-recorded payment): the invoice fails with the reason, and stays queued.
    _ready(client, admin)
    other, other_h = _org(client, "noaddress@example.com")
    client.put(f"{_console(other)}/details", headers=other_h, json={})
    granted = client.post(f"{ADMIN}/subscriptions", headers=admin, json={
        "org_id": other, "plan_code": "growth_o", "interval": "month", "amount_received": 100000})
    assert granted.status_code == 201, granted.text
    run = client.post(f"{ADMIN}/invoices/run-queue", headers=admin).json()
    assert run["issued"] == 1 and len(run["failed"]) == 1
    assert "billing details are incomplete" in run["failed"][0]["error"] and "Address" in run["failed"][0]["error"]
    queue = client.get(f"{ADMIN}/invoices?status=queued", headers=admin).json()
    assert queue["counts"] == {"queued": 1, "failing": 1, "issued": 1}
    assert queue["items"][0]["owner"] == "Org noaddress@example.com" and queue["items"][0]["late"] is False
    assert job_issue_invoices(db_session) == 0  # the worker waits an hour before retrying a failure

    fill_billing_details(client, other, other_h)
    assert client.post(f"{ADMIN}/invoices/run-queue", headers=admin).json() == {"issued": 1, "failed": [], "missing": []}
    db_session.expire_all()
    assert db_session.query(Invoice).filter(Invoice.status == "issued").count() == 2
    assert db_session.query(Order).filter(Order.id == order_id).one().status == "paid"


def test_export_invoices_need_the_lut_and_stay_in_usd(client, db_session, admin):
    _plan(db_session)
    make_ready(client, admin)
    org_id, h = _org(client, "abroad@example.com", country="US")
    order_id = _buy(client, admin, org_id, h, method="paypal", amount="29.00")
    assert job_issue_invoices(db_session) == 0  # PayPal is on, so the seller needs this year's LUT first
    year = gst.financial_year(gst.india_now())
    client.put(f"{ADMIN}/seller", headers=admin, json={**SELLER, "lut_arn": "AD2003260012345", "lut_financial_year": year})
    assert job_issue_invoices(db_session) == 1

    db_session.expire_all()
    invoice = db_session.query(Invoice).filter(Invoice.order_id == order_id).one()
    doc = invoice.document_json
    assert doc["currency"] == "usd" and doc["total"] == 2900 and doc["taxable_value"] == 2900
    assert doc["supply"] == "export" and doc["taxes"] == [{"name": "IGST", "rate": 0, "amount": 0}]
    assert doc["export"]["lut_arn"] == "AD2003260012345" and doc["export"]["purpose_code"] == "P0802"
    assert doc["buyer"]["country"] == "United States" and doc["buyer"]["gstin"] is None
    assert doc["place_of_supply"] == "Outside India (United States)" and doc["payment"]["method"] == "PayPal"
    assert client.get(f"{_console(org_id)}/invoices/{invoice.id}/pdf", headers=h).status_code == 200


def test_free_orders_get_no_invoice(client, db_session, admin):
    _plan(db_session)
    org_id, h = _org(client, "free@example.com")
    _coupon(client, admin, code="ALLFREE", percent_off=100)
    resp = _checkout(client, org_id, h, coupon="ALLFREE").json()
    assert resp["status"] == "active", resp  # paid at once, no invoice
    assert db_session.query(Invoice).count() == 0
    assert client.get(f"{_console(org_id)}/invoices", headers=h).json() == []


def test_preview_pdf_and_finance_only(client, db_session, admin):
    preview = client.get(f"{ADMIN}/seller/preview.pdf", headers=admin)  # works before the details are complete
    assert preview.status_code == 200 and preview.content.startswith(b"%PDF")
    _ready(client, admin)
    assert client.get(f"{ADMIN}/seller/preview.pdf", headers=admin).content != preview.content
    org_id, h = _org(client, "nosy@example.com")
    for method, path in (("get", "/invoices"), ("post", "/invoices/run-queue"), ("get", "/seller/preview.pdf")):
        assert getattr(client, method)(f"{ADMIN}{path}", headers=h).status_code == 403


def test_upgrade_queues_orders_paid_before_the_queue_existed(client, db_session, admin):
    from alembic import command
    from alembic.config import Config
    from app.db.session import dispose_all_engines
    from tests.conftest import SERVER_ROOT

    _plan(db_session)
    org_id, h = _org(client, "legacy@example.com")
    order_id = _buy(client, admin, org_id, h)
    db_session.close()
    dispose_all_engines()
    cfg = Config(str(SERVER_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(SERVER_ROOT / "alembic"))
    command.downgrade(cfg, "m3b4c5d6e7f8")  # the invoice is dropped with the queue columns
    command.upgrade(cfg, "head")
    dispose_all_engines()
    rows = client.get(f"{_console(org_id)}/invoices", headers=h).json()
    assert [(r["order_id"], r["status"], r["total"]) for r in rows] == [(order_id, "queued", 249900)]
