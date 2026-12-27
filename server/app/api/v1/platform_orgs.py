"""Platform admin organizations API (/api/v1/platform/organizations): list, view, create for a customer, assign a
new owner, set up its own database, suspend, reactivate and delete. Deleting archives: the row, its
orders and subscriptions stay."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import get_platform_db, require_platform_role
from app.core.config import get_settings
from app.core.errors import VhealthError
from app.core.security import decrypt_secret, encrypt_secret, utcnow
from app.models.organization import Organization, OrganizationInvite, OrganizationMember
from app.models.billing import Order, Subscription
from app.models.oauth import DeveloperApp
from app.models.platform import User
from app.models.support import SupportTicket
from app.services import (audit_service, email_service, entitlements_service, identity_service, order_service,
                          organization_service, renewal_service, storage_service)

router = APIRouter(prefix="/platform/organizations", tags=["platform-orgs"])


def _org_detail(org: Organization) -> dict[str, Any]:
    """An organization as the admin site sees it."""
    return {
        "id": org.id,
        "name": org.name,
        "slug": org.slug,
        "billing_country": org.billing_country,
        "status": org.status,
        "created_by": org.created_by,
        "created_at": org.created_at.isoformat() if org.created_at else None,
        "deleted_at": org.deleted_at.isoformat() if org.deleted_at else None,
    }


def _org(platform_db: Session, org_id: int, *, deleted_ok: bool = False) -> Organization:
    """The organization, or 404; a deleted one is 409 unless ``deleted_ok``."""
    org = platform_db.get(Organization, org_id)
    if org is None:
        raise VhealthError(404, "not_found", "Organization not found")
    if org.deleted_at is not None and not deleted_ok:
        raise VhealthError(409, "org_deleted", "This organization is deleted.")
    return org


def _active_user(platform_db: Session, email: str) -> User:
    """The signed-up, active, verified account with this email (404 / 409 explain what's missing)."""
    email = email.strip().lower()
    user = platform_db.query(User).filter(User.email == email, User.deleted_at.is_(None)).first()
    if user is None:
        raise VhealthError(404, "owner_not_found", f"Nobody has signed up as {email}. Ask them to create an account first.")
    if not user.is_active:
        raise VhealthError(409, "owner_inactive", f"{email}'s account is {user.status}. Reactivate it first.")
    try:
        identity_service.require_verified_email(user)  # only when EMAIL_VERIFICATION_REQUIRED is on
    except VhealthError:
        raise VhealthError(409, "owner_unverified", f"{email} hasn't verified their email address yet.") from None
    return user


class OrgDatabaseRequest(BaseModel):
    """The organization's own database (Postgres or MySQL URL with user and password)."""
    url: str = Field(min_length=10, max_length=2000)


def _database_host(org: Organization) -> str | None:
    """The host of the organization's own database (never the URL or password), or None."""
    from sqlalchemy.engine import make_url
    return make_url(decrypt_secret(org.database_url_encrypted)).host if org.database_url_encrypted else None


class AssignOwnerRequest(BaseModel):
    """The account that takes over an organization."""
    email: str = Field(min_length=3, max_length=320)


class CreateOrgRequest(BaseModel):
    """An organization for a customer, owned by their existing account."""
    name: str = Field(min_length=1, max_length=200)
    owner_email: str = Field(min_length=3, max_length=320)
    billing_country: str = Field(default="IN", pattern="^[A-Z]{2}$")
    gstin: str | None = Field(default=None, max_length=15)


def _live_subs(platform_db: Session, org_ids: list[int]) -> dict[int, Subscription]:
    """Each organization's live (active, trialing or past-due) subscription, by organization id."""
    if not org_ids:
        return {}
    rows = platform_db.query(Subscription).filter(
        Subscription.owner_type == "organization", Subscription.owner_id.in_(org_ids),
        Subscription.status.in_(("active", "trialing", "past_due"))).order_by(Subscription.id)
    return {s.owner_id: s for s in rows}


@router.get("")
def list_organizations(
    status: str | None = None,
    q: str | None = Query(None, description="Search by name or slug"),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    ctx=Depends(require_platform_role("platform_readonly")),
    platform_db: Session = Depends(get_platform_db),
):
    """Organizations, filtered by status or name, paged, each with its live plan (None = Free). Deleted ones
    show only with ``status=deleted``."""
    query = platform_db.query(Organization)
    if status == "deleted":
        query = query.filter(Organization.deleted_at.isnot(None))
    else:
        query = query.filter(Organization.deleted_at.is_(None))
        if status:
            query = query.filter(Organization.status == status)
    if q:
        query = query.filter(Organization.name.ilike(f"%{q}%") | Organization.slug.ilike(f"%{q}%"))
    total = query.count()
    orgs = query.order_by(Organization.created_at.desc(), Organization.id.desc()).offset(offset).limit(limit).all()
    subs = _live_subs(platform_db, [o.id for o in orgs])
    items = []
    for o in orgs:
        sub = subs.get(o.id)
        row = renewal_service.subscription_row(platform_db, sub) if sub else None
        items.append({**_org_detail(o), "plan": {"name": row["plan_name"], "status": row["status"]} if row else None})
    return {"items": items, "total": total}


@router.post("", status_code=201)
def create_organization(
    payload: CreateOrgRequest,
    ctx=Depends(require_platform_role("platform_admin")),
    platform_db: Session = Depends(get_platform_db),
):
    """Create an organization for a customer: their account (by email) becomes the owner (audited).

    Raises VhealthError(404) when nobody has signed up with the email, (409, "owner_inactive") for a disabled
    or suspended account and (409, "owner_unverified") until they verify it. Add a plan afterwards with POST /platform/billing/subscriptions.
    """
    owner = _active_user(platform_db, payload.owner_email)
    org = organization_service.create_organization(platform_db, owner, payload.name, payload.billing_country,
                                                   payload.gstin or None)
    audit_service.record(platform_db, "user", ctx.user.id, "org_created_for_customer", target_type="organization",
                         target_id=org.id, org_id=org.id, after={"owner_user_id": owner.id, "billing_country": org.billing_country})
    return get_organization(org.id, ctx, platform_db)


@router.get("/{org_id}")
def get_organization(
    org_id: int,
    ctx=Depends(require_platform_role("platform_readonly")),
    platform_db: Session = Depends(get_platform_db),
):
    """One organization (deleted ones too): members with emails and account status, GSTIN, live subscription,
    apps, recent orders and open tickets."""
    org = _org(platform_db, org_id, deleted_ok=True)
    members = (platform_db.query(OrganizationMember, User.email, User.status)
               .join(User, User.id == OrganizationMember.user_id)
               .filter(OrganizationMember.org_id == org_id, OrganizationMember.status == "active")
               .order_by(OrganizationMember.id).all())
    sub = _live_subs(platform_db, [org_id]).get(org_id)
    orders = (platform_db.query(Order).filter(Order.owner_type == "organization", Order.owner_id == org_id)
              .order_by(Order.created_at.desc(), Order.id.desc()).limit(20).all())
    apps = platform_db.query(DeveloperApp).filter(DeveloperApp.org_id == org_id).order_by(DeveloperApp.id).all()
    return {
        **_org_detail(org),
        "gstin": organization_service.org_gstin(platform_db, org_id),
        "members": [{"user_id": m.user_id, "email": email, "role": m.role, "account_status": account}
                    for m, email, account in members],
        "subscription": renewal_service.subscription_row(platform_db, sub) if sub else None,
        "apps": [{"id": a.id, "name": a.name, "status": a.status} for a in apps],
        "orders": [order_service.order_row(o) for o in orders],
        "open_tickets": platform_db.query(SupportTicket).filter(
            SupportTicket.org_id == org_id, SupportTicket.status.in_(("open", "pending"))).count(),
        "own_database": _database_host(org),
        "own_database_allowed": bool(entitlements_service.resolve_entitlements(
            platform_db, "organization", org_id).features.get("own_database")),
    }


@router.post("/{org_id}/suspend")
def suspend_organization(
    org_id: int,
    ctx=Depends(require_platform_role("platform_admin")),
    platform_db: Session = Depends(get_platform_db),
):
    """Suspend an organization: its apps and members are blocked (audited)."""
    org = _org(platform_db, org_id)
    org.status = "suspended"
    audit_service.record(platform_db, "user", ctx.user.id, "org_suspended",
                        target_type="organization", target_id=org_id)
    platform_db.commit()
    return {"status": "suspended"}


@router.post("/{org_id}/reactivate")
def reactivate_organization(
    org_id: int,
    ctx=Depends(require_platform_role("platform_admin")),
    platform_db: Session = Depends(get_platform_db),
):
    """Undo a suspension (audited)."""
    org = _org(platform_db, org_id)
    org.status = "active"
    audit_service.record(platform_db, "user", ctx.user.id, "org_reactivated",
                        target_type="organization", target_id=org_id)
    platform_db.commit()
    return {"status": "active"}


@router.post("/{org_id}/owner")
def assign_owner(
    org_id: int,
    payload: AssignOwnerRequest,
    ctx=Depends(require_platform_role("platform_admin")),
    platform_db: Session = Depends(get_platform_db),
):
    """Hand an organization to a new owner, e.g. when its only owner disabled their account (audited, emailed).

    The account (existing, active, verified) becomes an owner, joining if it wasn't a member; other owners
    become admins so there's one clear owner.
    """
    org = _org(platform_db, org_id)
    owner = _active_user(platform_db, payload.email)
    previous = []
    for m in platform_db.query(OrganizationMember).filter(OrganizationMember.org_id == org_id):
        if m.user_id == owner.id:
            continue
        if m.role == "owner" and m.status == "active":
            m.role = "admin"
            previous.append(m.user_id)
    member = platform_db.query(OrganizationMember).filter(
        OrganizationMember.org_id == org_id, OrganizationMember.user_id == owner.id).first()
    if member is None:
        platform_db.add(OrganizationMember(org_id=org_id, user_id=owner.id, role="owner", status="active"))
    else:
        member.role, member.status = "owner", "active"
    audit_service.record(platform_db, "user", ctx.user.id, "org_owner_assigned", target_type="organization",
                         target_id=org_id, org_id=org_id, after={"owner_user_id": owner.id, "demoted_user_ids": previous})
    platform_db.commit()
    email_service.queue_email(
        platform_db, owner.email, f"You now own {org.name} on Vhealth",
        f"Vhealth support made you the owner of {org.name}. Manage its members, apps and plan at "
        f"{get_settings().console_base_url}/?org={org_id}.", template="org_owner_assigned")
    return get_organization(org_id, ctx, platform_db)


@router.delete("/{org_id}")
def delete_organization(
    org_id: int,
    ctx=Depends(require_platform_role("platform_admin")),
    platform_db: Session = Depends(get_platform_db),
):
    """Delete an organization (audited). It's archived, not erased: the row, orders, subscriptions and tickets stay
    for the books, but it leaves every member's list, its apps stop working, its plan ends now, unpaid orders
    are canceled and invites are withdrawn.

    Raises VhealthError(409, "payment_awaiting_approval") while a payment waits for an admin: decide it first.
    """
    org = _org(platform_db, org_id)
    if order_service.awaiting_approval(platform_db, "organization", org_id):
        raise VhealthError(409, "payment_awaiting_approval",
                           "A payment from this organization is waiting for approval. Approve or reject it first.")
    now = utcnow()
    order_service.cancel_pending(platform_db, "organization", org_id)
    ended = []
    for sub in _live_subs(platform_db, [org_id]).values():
        sub.status, sub.canceled_at, sub.ended_at = "canceled", now, now
        ended.append(sub.id)
    platform_db.query(DeveloperApp).filter(DeveloperApp.org_id == org_id).update(
        {"status": "disabled"}, synchronize_session=False)  # their tokens stop working
    platform_db.query(OrganizationInvite).filter(OrganizationInvite.org_id == org_id).delete(synchronize_session=False)
    org.status, org.deleted_at = "deleted", now
    audit_service.record(platform_db, "user", ctx.user.id, "org_deleted", target_type="organization",
                         target_id=org_id, org_id=org_id, after={"ended_subscription_ids": ended})
    platform_db.commit()
    return {"status": "deleted"}


@router.put("/{org_id}/database")
def set_org_database(
    org_id: int,
    payload: OrgDatabaseRequest,
    ctx=Depends(require_platform_role("platform_admin")),
    platform_db: Session = Depends(get_platform_db),
):
    """Give an organization its own database.

    From now on, health data written through its apps lives there; sign-in and accounts stay on the platform.
    Data already stored isn't copied. Needs the plan feature ``own_database`` (409 ``plan_feature_required``);
    the URL must pass the SSRF checks and connect (422 ``database_unreachable``), and the tables are created.
    """
    org = _org(platform_db, org_id)
    if not entitlements_service.resolve_entitlements(platform_db, "organization", org_id).features.get("own_database"):
        raise VhealthError(409, "plan_feature_required",
                           "This organization's plan doesn't include its own database (Scale or Enterprise).",
                           details={"feature": "own_database"})
    org.database_url_encrypted = encrypt_secret(storage_service.check_database(payload.url))
    audit_service.record(platform_db, "user", ctx.user.id, "org_database_set", target_type="organization",
                         target_id=org_id, org_id=org_id, after={"host": _database_host(org)})
    platform_db.commit()
    return get_organization(org_id, ctx, platform_db)


@router.delete("/{org_id}/database")
def remove_org_database(
    org_id: int,
    ctx=Depends(require_platform_role("platform_admin")),
    platform_db: Session = Depends(get_platform_db),
):
    """Go back to platform storage for this organization's apps (audited). What's in their database stays there and
    isn't copied back."""
    org = _org(platform_db, org_id, deleted_ok=True)
    before = _database_host(org)
    org.database_url_encrypted = None
    audit_service.record(platform_db, "user", ctx.user.id, "org_database_removed", target_type="organization",
                         target_id=org_id, org_id=org_id, before={"host": before})
    platform_db.commit()
    return get_organization(org_id, ctx, platform_db)
