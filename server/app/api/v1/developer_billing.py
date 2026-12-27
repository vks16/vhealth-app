"""Developer billing API (/api/v1/developer/organizations/{id}/billing): checkout, orders, payments, coupons, the subscription,
billing details and invoices."""
from __future__ import annotations


from fastapi import APIRouter, Depends, File, Form, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import get_auth_context, get_platform_db
from app.core.errors import VhealthError
from app.models.pricing import Plan, PlanVersion
from app.core.config import get_settings
from app.services import audit_service, billing_service, checkout_service, organization_service, renewal_service

router = APIRouter(prefix="/developer", tags=["developer-billing"])


class OrgCheckoutRequest(BaseModel):
    """Choose a plan and interval, optionally with a coupon code."""
    org_id: int
    plan_code: str
    interval: str = "month"
    coupon_code: str | None = None
    # Unused since orders (payments return to the order page); still checked when sent.
    success_url: str | None = None
    cancel_url: str | None = None


@router.post("/organizations/{org_id}/billing/checkout")
def org_checkout(
    org_id: int,
    payload: OrgCheckoutRequest,
    ctx=Depends(get_auth_context),
    platform_db: Session = Depends(get_platform_db),
):
    """Choose a plan: a card-free trial, or an order to pay (`order_id`), paid at once when free."""
    organization_service.require_org_role(platform_db, org_id, ctx.user.id, "billing")
    console = get_settings().console_base_url.rstrip("/") + "/"
    for url in (payload.success_url, payload.cancel_url):
        if url is not None and not url.startswith(console):
            raise VhealthError(422, "invalid_return_url", f"Return URLs must be on {console}")
    org = organization_service.get_org(platform_db, org_id, ctx.user.id)
    result = checkout_service.start_org_checkout(
        platform_db, org, ctx.user, payload.plan_code, payload.interval, coupon_code=payload.coupon_code or None,
    )
    audit_service.record(platform_db, "user", ctx.user.id, "subscription_checkout_started",
                         target_type="order" if result["order_id"] else "subscription",
                         target_id=result["order_id"] or result["subscription_id"], org_id=org_id,
                         after={k: result.get(k) for k in ("plan_code", "status", "coupon", "subscription_id")})
    return result


def _org_order(platform_db: Session, org_id: int, order_id: int):
    """The organization's order with this id, or 404 (orders are private to their organization)."""
    from app.models.billing import Order
    order = platform_db.query(Order).filter(
        Order.id == order_id, Order.owner_type == "organization", Order.owner_id == org_id).first()
    if order is None:
        raise VhealthError(404, "not_found", "Order not found")
    return order


@router.get("/organizations/{org_id}/billing/orders")
def list_org_orders(
    org_id: int,
    ctx=Depends(get_auth_context),
    platform_db: Session = Depends(get_platform_db),
):
    """The organization's orders, newest first."""
    from app.models.billing import Order
    from app.services import order_service
    organization_service.require_org_role(platform_db, org_id, ctx.user.id, "viewer", allow_suspended=True)
    orders = platform_db.query(Order).filter(Order.owner_type == "organization", Order.owner_id == org_id) \
        .order_by(Order.id.desc()).limit(50).all()
    return [{k: v for k, v in order_service.order_out(platform_db, o).items() if k != "pay"} for o in orders]


@router.get("/organizations/{org_id}/billing/orders/{order_id}")
def get_org_order(
    org_id: int,
    order_id: int,
    ctx=Depends(get_auth_context),
    platform_db: Session = Depends(get_platform_db),
):
    """One order, with how to pay it while it's pending."""
    from app.services import order_service
    organization_service.require_org_role(platform_db, org_id, ctx.user.id, "viewer", allow_suspended=True)
    return order_service.order_out(platform_db, _org_order(platform_db, org_id, order_id))


class PayRequest(BaseModel):
    """Which hosted payment method to start."""
    method: str


@router.post("/organizations/{org_id}/billing/orders/{order_id}/pay")
def pay_org_order(
    org_id: int,
    order_id: int,
    payload: PayRequest,
    ctx=Depends(get_auth_context),
    platform_db: Session = Depends(get_platform_db),
):
    """Start a hosted payment (e.g. Razorpay) for exactly this order's amount; returns the page URL."""
    from app.services import order_service
    organization_service.require_org_role(platform_db, org_id, ctx.user.id, "billing")
    url = order_service.start_hosted_payment(platform_db, _org_order(platform_db, org_id, order_id), payload.method)
    return {"url": url}


@router.post("/organizations/{org_id}/billing/orders/{order_id}/paid")
def report_org_payment(
    org_id: int,
    order_id: int,
    method: str = Form(...),
    transaction_id: str = Form(..., max_length=100),
    amount: str = Form(..., max_length=20),
    paid_at: str = Form(..., max_length=40),
    payer_name: str = Form("", max_length=200),
    note: str = Form("", max_length=1000),
    screenshot: UploadFile | None = File(None),
    ctx=Depends(get_auth_context),
    platform_db: Session = Depends(get_platform_db),
):
    """ "I have paid" for UPI or PayPal: opens a billing ticket with the order and emails the admins."""
    from app.services import object_storage, order_service
    organization_service.require_org_role(platform_db, org_id, ctx.user.id, "billing")
    order = _org_order(platform_db, org_id, order_id)
    data = None
    if screenshot is not None and screenshot.filename:
        data = screenshot.file.read(object_storage.MAX_PROOF_BYTES + 1)  # sync route: DB work stays off the event loop
    order_service.submit_proof(platform_db, order, ctx.user, method=method, transaction_id=transaction_id,
                               amount=amount, paid_at=paid_at, payer_name=payer_name, note=note, file=data)
    audit_service.record(platform_db, "user", ctx.user.id, "order_payment_submitted", target_type="order",
                         target_id=order.id, org_id=org_id, after={"method": method, "ticket_id": order.ticket_id})
    return order_service.order_out(platform_db, order)


# --- Billing details and invoices ---

class CustomerDetailsRequest(BaseModel):
    """Name and address printed on the organization's invoices; blanks allowed (listed as missing)."""
    name: str = Field("", max_length=300)
    line1: str = Field("", max_length=300)
    line2: str = Field("", max_length=300)
    city: str = Field("", max_length=300)
    postal_code: str = Field("", max_length=30)
    state_code: str = Field("", max_length=10)
    region: str = Field("", max_length=300)
    country_name: str = Field("", max_length=300)
    gstin: str = Field("", max_length=30)


@router.get("/organizations/{org_id}/billing/details")
def get_billing_details(
    org_id: int,
    ctx=Depends(get_auth_context),
    platform_db: Session = Depends(get_platform_db),
):
    """The organization's invoice name and address (Indian state and GSTIN for India) and what's still missing."""
    from app.services import customer_billing_service
    organization_service.require_org_role(platform_db, org_id, ctx.user.id, "viewer", allow_suspended=True)
    org = organization_service.get_org(platform_db, org_id, ctx.user.id)
    return customer_billing_service.view(platform_db, "organization", org_id, org.billing_country)


@router.put("/organizations/{org_id}/billing/details")
def update_billing_details(
    org_id: int,
    payload: CustomerDetailsRequest,
    ctx=Depends(get_auth_context),
    platform_db: Session = Depends(get_platform_db),
):
    """Save the billing details (owner, admin or billing role); required before paying. 422 names each bad field."""
    from app.services import customer_billing_service
    organization_service.require_org_role(platform_db, org_id, ctx.user.id, "billing", allow_suspended=True)
    org = organization_service.get_org(platform_db, org_id, ctx.user.id)
    out = customer_billing_service.save(platform_db, "organization", org_id, org.billing_country, payload.model_dump())
    audit_service.record(platform_db, "user", ctx.user.id, "billing_details_updated", target_type="organization",
                         target_id=org_id, org_id=org_id,
                         after={"filled": sorted(k for k, v in out["details"].items() if v)})  # names only, no address
    return out


@router.get("/organizations/{org_id}/billing/invoices")
def list_org_invoices(
    org_id: int,
    ctx=Depends(get_auth_context),
    platform_db: Session = Depends(get_platform_db),
):
    """The organization's invoices, newest payment first, each with its credit notes; ``queued`` ones are still being
    prepared (no number yet)."""
    from app.models.billing import Invoice, Order
    from app.services import invoice_service
    organization_service.require_org_role(platform_db, org_id, ctx.user.id, "viewer", allow_suspended=True)
    from app.models.billing import CreditNote
    from app.services import credit_note_service
    rows = platform_db.query(Invoice, Order).join(Order, Order.id == Invoice.order_id).filter(
        Order.owner_type == "organization", Order.owner_id == org_id).order_by(Invoice.paid_at.desc(), Invoice.id.desc()).limit(100).all()
    ids = [i.id for i, _ in rows]
    notes: dict[int, list] = {}
    for note in platform_db.query(CreditNote).filter(CreditNote.invoice_id.in_(ids), CreditNote.number.isnot(None)) \
            .order_by(CreditNote.id) if ids else []:
        notes.setdefault(note.invoice_id, []).append(credit_note_service.note_row(note))
    return [invoice_service.invoice_row(i) | {"plan": order.snapshot_json["plan"]["name"], "interval": order.interval,
                                              "credit_notes": notes.get(i.id, [])}
            for i, order in rows]


@router.get("/organizations/{org_id}/billing/invoices/{invoice_id}/pdf")
def org_invoice_pdf(
    org_id: int,
    invoice_id: int,
    ctx=Depends(get_auth_context),
    platform_db: Session = Depends(get_platform_db),
):
    """Download one of the organization's invoices, rebuilt from its saved document (409 while still queued)."""
    from app.api.v1.platform_billing import pdf_response
    from app.models.billing import Invoice, Order
    from app.services import invoice_service
    organization_service.require_org_role(platform_db, org_id, ctx.user.id, "viewer", allow_suspended=True)
    invoice = platform_db.query(Invoice).join(Order, Order.id == Invoice.order_id).filter(
        Invoice.id == invoice_id, Order.owner_type == "organization", Order.owner_id == org_id).first()
    if invoice is None:
        raise VhealthError(404, "not_found", "Invoice not found")
    return pdf_response(*invoice_service.pdf(platform_db, invoice))


@router.get("/organizations/{org_id}/billing/credit-notes/{note_id}/pdf")
def org_credit_note_pdf(
    org_id: int,
    note_id: int,
    ctx=Depends(get_auth_context),
    platform_db: Session = Depends(get_platform_db),
):
    """Download a credit note against one of the organization's invoices."""
    from app.api.v1.platform_billing import pdf_response
    from app.models.billing import CreditNote, Invoice, Order
    from app.services import credit_note_service
    organization_service.require_org_role(platform_db, org_id, ctx.user.id, "viewer", allow_suspended=True)
    note = platform_db.query(CreditNote).join(Invoice, Invoice.id == CreditNote.invoice_id) \
        .join(Order, Order.id == Invoice.order_id).filter(
            CreditNote.id == note_id, CreditNote.number.isnot(None),
            Order.owner_type == "organization", Order.owner_id == org_id).first()
    if note is None:
        raise VhealthError(404, "not_found", "Credit note not found")
    return pdf_response(*credit_note_service.pdf(platform_db, note))


@router.get("/organizations/{org_id}/billing/subscription")
def org_subscription(
    org_id: int,
    ctx=Depends(get_auth_context),
    platform_db: Session = Depends(get_platform_db),
):
    """The organization's current subscription with plan and coupon, or ``{"status": "none"}``."""
    organization_service.require_org_role(platform_db, org_id, ctx.user.id, "viewer", allow_suspended=True)
    sub = billing_service.get_subscription(platform_db, "organization", org_id)
    if sub is None:
        return {"status": "none"}
    plan = (
        platform_db.query(Plan)
        .join(PlanVersion, PlanVersion.plan_id == Plan.id)
        .filter(PlanVersion.id == sub.plan_version_id)
        .first()
    )
    coupon = None
    if sub.coupon_redemption_id:
        from app.models.pricing import Coupon, CouponRedemption, CouponVersion
        row = (platform_db.query(Coupon.code, CouponRedemption.discount_snapshot_json)
               .join(CouponVersion, CouponVersion.coupon_id == Coupon.id)
               .join(CouponRedemption, CouponRedemption.coupon_version_id == CouponVersion.id)
               .filter(CouponRedemption.id == sub.coupon_redemption_id).first())
        if row:
            snap = row[1] or {}
            coupon = {"code": row[0], "amount_after": snap.get("amount_after")}
    return {
        "id": sub.id,
        "status": sub.status,
        "provider": sub.provider,
        "plan_version_id": sub.plan_version_id,
        "plan_code": plan.code if plan else None,
        "plan_name": plan.name if plan else None,
        "current_period_start": sub.current_period_start.isoformat() if sub.current_period_start else None,
        "currency": sub.currency,
        "interval": sub.interval,
        "unit_amount": sub.unit_amount,
        "trial_ends_at": sub.trial_ends_at.isoformat() if sub.trial_ends_at else None,
        "current_period_end": sub.current_period_end.isoformat() if sub.current_period_end else None,
        "cancel_at_period_end": sub.cancel_at_period_end,
        "coupon": coupon,
        # What renewing costs now per interval (the plan's latest version), for the console's Renew card.
        "renew_prices": renewal_service.renew_prices(platform_db, sub) if sub.status == "active" else {},
    }

@router.get("/plans/{plan_code}")
def get_plan_offer(
    plan_code: str,
    ctx=Depends(get_auth_context),
    platform_db: Session = Depends(get_platform_db),
):
    """A developer plan as the signed-in person may buy it: public plans, and private plans that list
    their email (the link an admin sends for a custom plan). Anything else is 404."""
    from app.services import pricing_service
    plan = platform_db.query(Plan).filter(Plan.code == plan_code, Plan.audience == "developer").first()
    if plan is None or plan.current_version_id is None or not pricing_service.plan_available_to(plan, ctx.user.email):
        raise VhealthError(404, "not_found", "Plan not found")
    pv = platform_db.query(PlanVersion).filter(PlanVersion.id == plan.current_version_id).first()
    return {
        "code": plan.code, "name": plan.name, "visibility": plan.visibility,
        "trial_days": pv.trial_days, "limits": pv.limits_json or {}, "features": pv.features_json or {},
        "prices": pricing_service.price_grid(platform_db, pv.id),
    }


class CouponLookupRequest(BaseModel):
    """A coupon code the customer typed."""
    code: str = Field(min_length=1, max_length=64)


@router.post("/organizations/{org_id}/billing/coupon")
def check_coupon(
    org_id: int,
    payload: CouponLookupRequest,
    ctx=Depends(get_auth_context),
    platform_db: Session = Depends(get_platform_db),
):
    """A coupon's terms if this person and organization may use it now, so the console can show discounted
    prices before checkout (which checks everything again, including the plan). 422 with the reason otherwise.

    Returns:
        The coupon's terms plus ``uses_left`` for this organization.
    """
    from app.services import coupon_service
    organization_service.require_org_role(platform_db, org_id, ctx.user.id, "billing")
    org = organization_service.get_org(platform_db, org_id, ctx.user.id)
    currency = "inr" if org.billing_country == "IN" else "usd"
    coupon, cv = coupon_service.find_valid(platform_db, payload.code, "organization", org_id, ctx.user, currency)
    used = coupon_service.customer_uses(platform_db, coupon.id, "organization", org_id)
    return {**coupon_service.terms_out(platform_db, coupon, cv), "uses_left": cv.max_per_customer - used}
