"""Platform admin billing API (/api/v1/platform/billing): subscriptions, invoices, orders (approve/reject), payment methods
and the seller's billing details printed on invoices."""
from __future__ import annotations


from fastapi import APIRouter, Depends, File, Query, Request, Response, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.api.deps import get_client_ip, get_platform_db, require_platform_role
from app.core.errors import VhealthError
from app.models.billing import CreditNote, Invoice, Order, Subscription
from app.services import audit_service, billing_details_service, invoice_service, renewal_service

router = APIRouter(prefix="/platform/billing", tags=["platform-billing"])


class ExtendTrialRequest(BaseModel):
    """Days to add to a trial."""
    days: int = Field(ge=1)


class ChangePlanRequest(BaseModel):
    """Move a subscription to another plan version and price."""
    plan_version_id: int
    plan_price_id: int


class GrantRequest(BaseModel):
    """Put an organization on a plan for one period: what was received offline (minor units, 0 = free) and a note to the customer."""
    org_id: int
    plan_code: str = Field(min_length=1, max_length=64)
    interval: str
    amount_received: int = Field(0, ge=0)
    note: str = Field("", max_length=2000)


@router.post("/subscriptions", status_code=201)
def grant_subscription(
    payload: GrantRequest,
    ctx=Depends(require_platform_role("platform_finance")),
    platform_db: Session = Depends(get_platform_db),
):
    """Add a subscription for any organization (extends the same plan, else replaces); recorded as a paid order and audited."""
    from app.models.organization import Organization
    org = platform_db.query(Organization).filter(Organization.id == payload.org_id,
                                                 Organization.deleted_at.is_(None)).first()
    if org is None:
        raise VhealthError(404, "not_found", "Organization not found")
    order, sub = renewal_service.admin_grant(platform_db, org, payload.plan_code, payload.interval,
                                             payload.amount_received, ctx.user, payload.note)
    platform_db.commit()
    return {"order_id": order.id, "subscription": renewal_service.subscription_row(platform_db, sub)}


@router.get("/subscriptions")
def list_subscriptions(
    status: str | None = None,
    owner_type: str | None = None,
    owner_id: int | None = None,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    ctx=Depends(require_platform_role("platform_finance")),
    platform_db: Session = Depends(get_platform_db),
):
    """Subscriptions filtered by status or owner, newest first, with owner and plan names."""
    query = platform_db.query(Subscription)
    if status:
        query = query.filter(Subscription.status == status)
    if owner_type:
        query = query.filter(Subscription.owner_type == owner_type)
    if owner_id is not None:
        query = query.filter(Subscription.owner_id == owner_id)
    total = query.count()
    subs = query.order_by(Subscription.created_at.desc()).offset(offset).limit(limit).all()
    return {"items": [renewal_service.subscription_row(platform_db, s) for s in subs], "total": total}


@router.get("/subscriptions/{sub_id}")
def get_subscription(
    sub_id: int,
    ctx=Depends(require_platform_role("platform_finance")),
    platform_db: Session = Depends(get_platform_db),
):
    """One subscription with its plan."""
    sub = platform_db.query(Subscription).filter(Subscription.id == sub_id).first()
    if sub is None:
        raise VhealthError(404, "not_found", "Subscription not found")
    return {
        "id": sub.id, "owner_type": sub.owner_type, "owner_id": sub.owner_id,
        "status": sub.status, "provider": sub.provider,
        "provider_subscription_id": sub.provider_subscription_id,
        "plan_version_id": sub.plan_version_id, "plan_price_id": sub.plan_price_id,
        "currency": sub.currency, "interval": sub.interval,
        "unit_amount": sub.unit_amount, "quantity": sub.quantity,
        "trial_ends_at": sub.trial_ends_at.isoformat() if sub.trial_ends_at else None,
        "current_period_start": sub.current_period_start.isoformat() if sub.current_period_start else None,
        "current_period_end": sub.current_period_end.isoformat() if sub.current_period_end else None,
        "cancel_at_period_end": sub.cancel_at_period_end,
        "created_at": sub.created_at.isoformat() if sub.created_at else None,
    }


@router.post("/subscriptions/{sub_id}/extend-trial")
def extend_trial(
    sub_id: int,
    payload: ExtendTrialRequest,
    ctx=Depends(require_platform_role("platform_admin")),
    platform_db: Session = Depends(get_platform_db),
):
    """Add days to a trial (audited)."""
    from datetime import timedelta
    sub = platform_db.query(Subscription).filter(Subscription.id == sub_id).first()
    if sub is None:
        raise VhealthError(404, "not_found", "Subscription not found")
    if sub.status != "trialing":
        raise VhealthError(400, "not_trialing", "Subscription is not in trial")
    if sub.trial_ends_at is None:
        raise VhealthError(400, "no_trial_date", "Subscription has no trial end date set")
    old_end = sub.trial_ends_at
    sub.trial_ends_at = sub.trial_ends_at + timedelta(days=payload.days)
    audit_service.record(platform_db, "user", ctx.user.id, "trial_extended",
                        target_type="subscription", target_id=sub_id,
                        before={"trial_ends_at": old_end.isoformat() if old_end else None},
                        after={"trial_ends_at": sub.trial_ends_at.isoformat()})
    platform_db.commit()
    return {"trial_ends_at": sub.trial_ends_at.isoformat()}


# --- Invoices ---

def pdf_response(filename: str, content: bytes) -> Response:
    """A PDF download that browsers and proxies don't keep."""
    return Response(content, media_type="application/pdf", headers={
        "Content-Disposition": f'attachment; filename="{filename}"', "Cache-Control": "no-store"})


@router.get("/invoices")
def list_invoices(
    status: str | None = Query(None, pattern="^(queued|issued)$"),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    ctx=Depends(require_platform_role("platform_finance")),
    platform_db: Session = Depends(get_platform_db),
):
    """Issued invoices (newest first) or the queue (oldest payment first, each with its last error), the counts,
    and the seller details still missing (the queue waits for them)."""
    query = platform_db.query(Invoice)
    if status:
        query = query.filter(Invoice.status == status)
    total = query.count()
    sort = (Invoice.paid_at, Invoice.id) if status == "queued" else (Invoice.issued_at.desc(), Invoice.id.desc())
    invoices = query.order_by(*sort).offset(offset).limit(limit).all()
    order_ids = [i.order_id for i in invoices if i.order_id]
    owners = {o.id: (o.snapshot_json.get("owner") or {}).get("name")
              for o in platform_db.query(Order).filter(Order.id.in_(order_ids))} if order_ids else {}
    counts = dict(platform_db.query(Invoice.status, func.count()).group_by(Invoice.status).all())
    failing = platform_db.query(Invoice).filter(Invoice.status == "queued", Invoice.last_error.isnot(None)).count()
    ids = [i.id for i in invoices]
    credited = dict(platform_db.query(CreditNote.invoice_id, func.sum(CreditNote.amount))
                    .filter(CreditNote.invoice_id.in_(ids)).group_by(CreditNote.invoice_id).all()) if ids else {}
    return {
        "items": [invoice_service.invoice_row(i, admin=True)
                  | {"owner": owners.get(i.order_id), "credited": int(credited.get(i.id) or 0)} for i in invoices],
        "total": total,
        "counts": {"queued": counts.get("queued", 0), "failing": failing, "issued": counts.get("issued", 0)},
        "missing": billing_details_service.missing(platform_db),
    }


@router.post("/invoices/run-queue")
def run_invoice_queue(
    request: Request,
    ctx=Depends(require_platform_role("platform_finance")),
    platform_db: Session = Depends(get_platform_db),
):
    """"Run now": issue every queued invoice, including ones that failed, and return each error.

    Takes the worker's ``issue_invoices`` lock, so it never runs alongside the worker (409 ``invoice_run_busy``).
    """
    from app.worker import _acquire_lock, _release_lock
    if not _acquire_lock(platform_db, "issue_invoices"):
        raise VhealthError(409, "invoice_run_busy", "Invoices are being issued right now. Try again in a minute.")
    try:
        result = invoice_service.issue_pending(platform_db, include_failed=True)
    finally:
        _release_lock(platform_db, "issue_invoices")
    audit_service.record(platform_db, "user", ctx.user.id, "invoice_queue_run", target_type="invoice",
                         ip=get_client_ip(request),
                         after={"issued": result["issued"], "failed": [f["id"] for f in result["failed"]]})
    return result


@router.get("/invoices/{invoice_id}/pdf")
def admin_invoice_pdf(
    invoice_id: int,
    ctx=Depends(require_platform_role("platform_finance")),
    platform_db: Session = Depends(get_platform_db),
):
    """Download an issued invoice (rebuilt from its saved document)."""
    invoice = platform_db.query(Invoice).filter(Invoice.id == invoice_id).first()
    if invoice is None:
        raise VhealthError(404, "not_found", "Invoice not found")
    return pdf_response(*invoice_service.pdf(platform_db, invoice))


class CreditNoteRequest(BaseModel):
    """A credit note: how much to credit (minor units, tax included) and why (printed on it)."""
    amount: int = Field(ge=1)
    reason: str = Field(min_length=3, max_length=300)


@router.post("/invoices/{invoice_id}/credit-notes", status_code=201)
def issue_credit_note(
    invoice_id: int,
    payload: CreditNoteRequest,
    request: Request,
    ctx=Depends(require_platform_role("platform_finance")),
    platform_db: Session = Depends(get_platform_db),
):
    """Credit (part of) an issued invoice, e.g. after a refund. Refunding the money is done separately."""
    from app.services import credit_note_service
    invoice = platform_db.query(Invoice).filter(Invoice.id == invoice_id).first()
    if invoice is None:
        raise VhealthError(404, "not_found", "Invoice not found")
    note = credit_note_service.issue(platform_db, invoice, payload.amount, " ".join(payload.reason.split()), ctx.user.id)
    audit_service.record(platform_db, "user", ctx.user.id, "credit_note_issued", target_type="credit_note",
                         target_id=note.id, ip=get_client_ip(request),
                         after={"invoice_id": invoice.id, "number": note.number, "amount": note.amount})
    return credit_note_service.note_row(note)


@router.get("/credit-notes")
def list_credit_notes(
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    ctx=Depends(require_platform_role("platform_finance")),
    platform_db: Session = Depends(get_platform_db),
):
    """Credit notes, newest first."""
    from app.services import credit_note_service
    query = platform_db.query(CreditNote).filter(CreditNote.number.isnot(None))
    notes = query.order_by(CreditNote.issued_at.desc(), CreditNote.id.desc()).offset(offset).limit(limit).all()
    return {"items": [credit_note_service.note_row(n) for n in notes], "total": query.count()}


@router.get("/credit-notes/{note_id}/pdf")
def admin_credit_note_pdf(
    note_id: int,
    ctx=Depends(require_platform_role("platform_finance")),
    platform_db: Session = Depends(get_platform_db),
):
    """Download a credit note (rebuilt from its saved document)."""
    from app.services import credit_note_service
    note = platform_db.query(CreditNote).filter(CreditNote.id == note_id, CreditNote.number.isnot(None)).first()
    if note is None:
        raise VhealthError(404, "not_found", "Credit note not found")
    return pdf_response(*credit_note_service.pdf(platform_db, note))


@router.get("/gstr1.csv")
def gstr1_csv(
    month: str = Query(..., pattern=r"^20[0-9]{2}-(0[1-9]|1[0-2])$"),
    ctx=Depends(require_platform_role("platform_finance")),
    platform_db: Session = Depends(get_platform_db),
):
    """Every invoice and credit note issued in the month (India time), one row each with its GSTR-1 section."""
    from app.services import gstr1_service
    return Response(gstr1_service.export_csv(platform_db, month), media_type="text/csv; charset=utf-8", headers={
        "Content-Disposition": f'attachment; filename="gstr1-{month}.csv"', "Cache-Control": "no-store"})


# --- Orders and manual payments ---

class ApproveOrderRequest(BaseModel):
    """An optional note to the customer when approving a payment."""
    note: str = Field(default="", max_length=2000)


class RejectOrderRequest(BaseModel):
    """The message to the customer when rejecting a payment (required)."""
    message: str = Field(min_length=3, max_length=2000)


def _order_or_404(platform_db: Session, order_id: int):
    """The order with this id, or 404."""
    from app.models.billing import Order
    order = platform_db.query(Order).filter(Order.id == order_id).first()
    if order is None:
        raise VhealthError(404, "not_found", "Order not found")
    return order


@router.get("/orders")
def list_orders(
    status: str | None = None,
    owner_id: int | None = None,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    ctx=Depends(require_platform_role("platform_finance")),
    platform_db: Session = Depends(get_platform_db),
):
    """Every order (payments), newest first, filterable by status or organization; rows from each order's snapshot."""
    from app.models.billing import Order
    from app.services import order_service
    query = platform_db.query(Order)
    if status:
        query = query.filter(Order.status == status)
    if owner_id is not None:
        query = query.filter(Order.owner_type == "organization", Order.owner_id == owner_id)
    total = query.count()
    rows = query.order_by(Order.created_at.desc(), Order.id.desc()).offset(offset).limit(limit).all()
    return {"items": [order_service.order_row(o) for o in rows], "total": total}


@router.get("/orders/{order_id}")
def get_order(
    order_id: int,
    ctx=Depends(require_platform_role("platform_support")),
    platform_db: Session = Depends(get_platform_db),
):
    """One order with everything needed to decide on it."""
    from app.services import order_service
    return order_service.order_out(platform_db, _order_or_404(platform_db, order_id), admin=True)


@router.post("/orders/{order_id}/approve")
def approve_order(
    order_id: int,
    payload: ApproveOrderRequest,
    ctx=Depends(require_platform_role("platform_finance")),
    platform_db: Session = Depends(get_platform_db),
):
    """Payment checked: the subscription starts now for one billing period; the buyer is emailed."""
    from app.services import order_service
    order = _order_or_404(platform_db, order_id)
    sub = order_service.approve(platform_db, order, ctx.user, payload.note)
    audit_service.record(platform_db, "user", ctx.user.id, "order_approved", target_type="order", target_id=order.id,
                         org_id=order.owner_id if order.owner_type == "organization" else None,
                         after={"subscription_id": sub.id, "amount": order.amount, "currency": order.currency})
    return order_service.order_out(platform_db, order, admin=True)


@router.post("/orders/{order_id}/reject")
def reject_order(
    order_id: int,
    payload: RejectOrderRequest,
    ctx=Depends(require_platform_role("platform_finance")),
    platform_db: Session = Depends(get_platform_db),
):
    """Payment not accepted: the order is payment_failed, its coupon use comes back, the buyer gets the message."""
    from app.services import order_service
    order = _order_or_404(platform_db, order_id)
    order_service.reject(platform_db, order, ctx.user, payload.message)
    audit_service.record(platform_db, "user", ctx.user.id, "order_rejected", target_type="order", target_id=order.id,
                         org_id=order.owner_id if order.owner_type == "organization" else None,
                         after={"amount": order.amount, "currency": order.currency})
    return order_service.order_out(platform_db, order, admin=True)


class MethodSettingsRequest(BaseModel):
    """A payment method's settings from the admin form, keyed by field name."""
    values: dict[str, str] = Field(default_factory=dict)


@router.get("/payment-methods")
def get_payment_methods(
    ctx=Depends(require_platform_role("platform_readonly")),
    platform_db: Session = Depends(get_platform_db),
):
    """Every installed payment method: switched on or not, configured or not, and its settings fields."""
    from app.services import order_service
    return order_service.payment_methods_admin(platform_db)


@router.put("/payment-methods/{key}")
def put_payment_method(
    key: str,
    payload: MethodSettingsRequest,
    ctx=Depends(require_platform_role("platform_admin")),
    platform_db: Session = Depends(get_platform_db),
):
    """Save one method's admin settings (e.g. the UPI ID). Which methods are on comes from PAYMENT_PROVIDERS."""
    from app.payments import registry
    from app.services import order_service
    provider = registry.get(key)
    before = registry.stored_settings(platform_db, provider) if provider else {}
    after = order_service.save_method_settings(platform_db, key, payload.values, ctx.user.id)
    audit_service.record(platform_db, "user", ctx.user.id, "payment_methods_updated", target_type="platform_setting",
                         before={"method": key, **before}, after={"method": key, **after})
    return order_service.payment_methods_admin(platform_db)


# --- Seller billing details ---

class SellerDetailsRequest(BaseModel):
    """The seller's billing details as the admin form sends them: every field, blanks allowed.

    Formats are checked in billing_details_service.save_details (GSTIN check digit, PIN, SAC, prefixes, …).
    """
    legal_name: str = Field("", max_length=300)
    trade_name: str = Field("", max_length=300)
    address_line1: str = Field("", max_length=300)
    address_line2: str = Field("", max_length=300)
    city: str = Field("", max_length=300)
    pin: str = Field("", max_length=20)
    state_code: str = Field("", max_length=10)
    gstin: str = Field("", max_length=30)
    email: str = Field("", max_length=300)
    sac_code: str = Field("", max_length=20)
    purpose_code: str = Field("", max_length=20)
    invoice_prefix: str = Field("", max_length=20)
    credit_note_prefix: str = Field("", max_length=20)
    signatory_name: str = Field("", max_length=300)
    designation: str = Field("", max_length=300)
    lut_arn: str = Field("", max_length=40)
    lut_financial_year: str = Field("", max_length=20)


@router.get("/seller")
def get_seller_details(
    ctx=Depends(require_platform_role("platform_finance")),
    platform_db: Session = Depends(get_platform_db),
):
    """The seller's billing details, the GST state list, which images are uploaded and what's still missing."""
    return billing_details_service.admin_view(platform_db)


@router.get("/seller/preview.pdf")
def preview_invoice(
    ctx=Depends(require_platform_role("platform_finance")),
    platform_db: Session = Depends(get_platform_db),
):
    """A sample invoice with the current seller details, logo and signature (the only way to see the uploaded images)."""
    from app.services import invoice_pdf
    doc = invoice_service.sample_document(billing_details_service.get_details(platform_db))
    images = {kind: getattr(billing_details_service.current_image(platform_db, kind), "png", None)
              for kind in billing_details_service.IMAGE_KINDS}
    return pdf_response("invoice-preview.pdf", invoice_pdf.render(doc, images))


@router.put("/seller")
def update_seller_details(
    payload: SellerDetailsRequest,
    request: Request,
    ctx=Depends(require_platform_role("platform_finance")),
    platform_db: Session = Depends(get_platform_db),
):
    """Save the seller's billing details (audited); 422 ``invalid_billing_details`` names each bad field."""
    before = billing_details_service.get_details(platform_db)
    after = billing_details_service.save_details(platform_db, payload.model_dump(), ctx.user.id)
    audit_service.record(platform_db, "user", ctx.user.id, "billing_details_updated", target_type="platform_setting",
                         before=before, after=after, ip=get_client_ip(request),
                         user_agent=request.headers.get("user-agent"))
    return billing_details_service.admin_view(platform_db)


@router.put("/seller/images/{kind}")
def upload_seller_image(
    kind: str,
    request: Request,
    file: UploadFile = File(...),
    ctx=Depends(require_platform_role("platform_finance")),
    platform_db: Session = Depends(get_platform_db),
):
    """Upload the invoice logo or signature (PNG or JPEG, up to 1 MB). The old version is deleted first, or kept
    hidden if issued invoices print it.

    The image is stored privately in the database and is never returned by any endpoint; it only appears
    inside invoice PDFs.
    """
    data = file.file.read(billing_details_service.MAX_UPLOAD_BYTES + 1)  # sync route keeps file work off the event loop
    info = billing_details_service.save_image(platform_db, kind, data)
    audit_service.record(platform_db, "user", ctx.user.id, "billing_image_uploaded", target_type="platform_setting",
                         after={"kind": kind, "bytes": info.get("bytes")}, ip=get_client_ip(request),
                         user_agent=request.headers.get("user-agent"))
    return billing_details_service.admin_view(platform_db)


@router.delete("/seller/images/{kind}")
def delete_seller_image(
    kind: str,
    request: Request,
    ctx=Depends(require_platform_role("platform_finance")),
    platform_db: Session = Depends(get_platform_db),
):
    """Stop using the invoice logo or signature (audited). Deleted, or kept hidden if issued invoices print it."""
    if billing_details_service.delete_image(platform_db, kind):
        audit_service.record(platform_db, "user", ctx.user.id, "billing_image_deleted", target_type="platform_setting",
                             before={"kind": kind}, ip=get_client_ip(request),
                             user_agent=request.headers.get("user-agent"))
    return billing_details_service.admin_view(platform_db)
