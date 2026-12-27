"""Developer console API (/api/v1/developer): organizations, members and invites, apps, usage and support.

Every route checks the caller's organization role through ``organization_service.require_org_role``.
Billing routes are in developer_billing.py.
"""
from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, Response
from urllib.parse import urlsplit

from pydantic import BaseModel, Field, field_validator
from sqlalchemy.orm import Session

from app.api.deps import OAUTH_SCOPES, get_auth_context, get_platform_db
from app.core.errors import VhealthError
from app.models.oauth import DeveloperApp
from app.models.platform import User
from app.services import audit_service, branding_service, organization_service

router = APIRouter(prefix="/developer", tags=["developer"])


class CreateOrgRequest(BaseModel):
    """Create an organization: name, billing country and optional GSTIN."""
    name: str = Field(min_length=1, max_length=200)
    billing_country: str = Field(default="IN", min_length=2, max_length=2)
    gstin: str | None = Field(default=None, max_length=15)  # optional, India only


class UpdateOrgRequest(BaseModel):
    """Edit an organization (admin or owner); omitted fields stay as they are."""
    name: str | None = None
    billing_country: str | None = None
    gstin: str | None = Field(default=None, max_length=15)  # "" clears it
    # White-label (plan feature ``white_label``); "" clears a value.
    brand_display_name: str | None = Field(default=None, max_length=200)
    brand_logo_url: str | None = Field(default=None, max_length=500, pattern=r"^(https://\S+)?$")
    brand_primary_color: str | None = Field(default=None, pattern=r"^(#[0-9a-fA-F]{6})?$")


class InviteMemberRequest(BaseModel):
    """Invite someone by email with a role (viewer, developer, billing or admin)."""
    email: str
    role: Literal["viewer", "billing", "developer", "admin"] = "developer"


class InviteAcceptRequest(BaseModel):
    """Accept an invite with the token from its link."""
    token: str


class UpdateMemberRoleRequest(BaseModel):
    """Change a member's role."""
    role: Literal["viewer", "billing", "developer", "admin"]


class CreateTicketRequest(BaseModel):
    """Open a support ticket for the organization."""
    subject: str = Field(min_length=1, max_length=300)
    body: str = Field(min_length=1, max_length=20000)
    category: str = "general"
    priority: str = "normal"


def _check_scopes(scopes: list[str] | None) -> list[str] | None:
    """Refuse (422) scopes an app may not request."""
    if scopes is None:
        return None
    unknown = sorted(set(scopes) - OAUTH_SCOPES)
    if unknown:
        raise ValueError(f"Unknown OAuth scope(s): {', '.join(unknown)}")
    return sorted(set(scopes))


def _check_redirect_uris(uris: list[str] | None) -> list[str] | None:
    """Exact-match redirect URIs: https, loopback http, or a reverse-DNS native app scheme."""
    if uris is None:
        return None
    for uri in uris:
        parts = urlsplit(uri)
        if not parts.scheme or parts.fragment:
            raise ValueError(f"Redirect URI must be absolute without a #fragment: {uri}")
        if parts.scheme == "https" and parts.netloc:
            continue
        if parts.scheme == "http" and parts.hostname in ("localhost", "127.0.0.1", "::1"):
            continue
        if parts.scheme not in ("http", "https") and "." in parts.scheme:
            continue  # e.g. com.example.app:/oauth/callback (RFC 8252 §7.1)
        raise ValueError(f"Redirect URI must use https (or http://localhost for development): {uri}")
    return uris


class CreateAppRequest(BaseModel):
    """Register an OAuth app: name, redirect URIs, scopes, public client or not."""
    name: str = Field(min_length=1, max_length=200)
    description: str | None = None
    redirect_uris: list[str] = []
    scopes: list[str] = []
    is_public: bool = False

    _scopes = field_validator("scopes")(classmethod(lambda cls, v: _check_scopes(v)))
    _uris = field_validator("redirect_uris")(classmethod(lambda cls, v: _check_redirect_uris(v)))


class UpdateAppRequest(BaseModel):
    """Edit an app; omitted fields stay as they are."""
    name: str | None = None
    description: str | None = None
    redirect_uris: list[str] | None = None
    scopes: list[str] | None = None
    logo_url: str | None = None
    is_public: bool | None = None

    _scopes = field_validator("scopes")(classmethod(lambda cls, v: _check_scopes(v)))
    _uris = field_validator("redirect_uris")(classmethod(lambda cls, v: _check_redirect_uris(v)))


def _audit(platform_db: Session, ctx, action: str, org_id: int | None, target_type: str | None = None,
           target_id: int | None = None, before: dict | None = None, after: dict | None = None) -> None:
    """Append-only audit trail. Payloads carry ids/roles/scopes, never emails or secrets."""
    audit_service.record(platform_db, "user", ctx.user.id, action, target_type=target_type, target_id=target_id,
                         org_id=org_id, before=before, after=after)


def _org_out(platform_db: Session, org, user_id: int) -> dict[str, Any]:
    """An organization as the console sees it: the caller's role, whether they may manage billing, its GSTIN,
    and its current plan (``plan`` is None on the free tier; ``plan.status`` "trialing" during a trial)."""
    from app.models.pricing import Plan, PlanVersion
    from app.services import billing_service
    from app.services.order_service import LIVE_STATUSES
    role = organization_service.member_role(platform_db, org.id, user_id)
    sub = billing_service.get_subscription(platform_db, "organization", org.id)
    plan = None
    if sub is not None and sub.status in LIVE_STATUSES:
        row = platform_db.query(Plan).join(PlanVersion, PlanVersion.plan_id == Plan.id).filter(PlanVersion.id == sub.plan_version_id).first()
        plan = {"code": row.code if row else None, "name": row.name if row else None, "status": sub.status}
    return {
        "id": org.id,
        "name": org.name,
        "slug": org.slug,
        "billing_country": org.billing_country,
        "gstin": organization_service.org_gstin(platform_db, org.id),
        "my_role": role,
        "can_manage_billing": role in organization_service.BILLING_ROLES,
        "plan": plan,
        "status": org.status,
        "brand_display_name": org.brand_display_name,
        "brand_logo_url": org.brand_logo_url,
        "brand_primary_color": org.brand_primary_color,
        "white_label": branding_service.allowed(platform_db, org.id),
        "own_database": bool(org.database_url_encrypted),  # app users' health data lives in its own database
        "created_at": org.created_at.isoformat() if org.created_at else None,
    }


def _app_out(app, include_secret: bool = False) -> dict[str, Any]:
    """An app as the console sees it; ``include_secret`` only right after creating or rotating."""
    out = {
        "id": app.id,
        "org_id": app.org_id,
        "client_id": app.client_id,
        "name": app.name,
        "description": app.description,
        "logo_url": app.logo_url,
        "redirect_uris": app.redirect_uris_json or [],
        "scopes": app.scopes_json or [],
        "is_public": app.is_public,
        "status": app.status,
        "created_at": app.created_at.isoformat() if app.created_at else None,
    }
    return out


@router.post("/organizations")
def create_org(
    payload: CreateOrgRequest,
    ctx=Depends(get_auth_context),
    platform_db: Session = Depends(get_platform_db),
):
    """Create an organization; the caller becomes its owner (email must be verified)."""
    org = organization_service.create_organization(platform_db, ctx.user, payload.name, payload.billing_country.upper(),
                                                   gstin=payload.gstin)
    _audit(platform_db, ctx, "org_created", org.id, "organization", org.id)
    return _org_out(platform_db, org, ctx.user.id)


@router.get("/organizations")
def list_orgs(
    ctx=Depends(get_auth_context),
    platform_db: Session = Depends(get_platform_db),
):
    """Organizations the caller belongs to, with their role, plan and whether they can manage billing."""
    orgs = organization_service.list_orgs(platform_db, ctx.user.id)
    return [_org_out(platform_db, o, ctx.user.id) for o in orgs]


@router.get("/organizations/{org_id}")
def get_org(
    org_id: int,
    ctx=Depends(get_auth_context),
    platform_db: Session = Depends(get_platform_db),
):
    """One organization the caller belongs to."""
    org = organization_service.get_org(platform_db, org_id, ctx.user.id)
    return _org_out(platform_db, org, ctx.user.id)


@router.patch("/organizations/{org_id}")
def update_org(
    org_id: int,
    payload: UpdateOrgRequest,
    ctx=Depends(get_auth_context),
    platform_db: Session = Depends(get_platform_db),
):
    """Edit name, billing country, GSTIN or branding (admin or owner).

    Setting branding needs a plan with white-labelled pages (403 ``plan_feature_required``); clearing it ("") doesn't.
    """
    org = organization_service.get_org(platform_db, org_id, ctx.user.id)
    organization_service.require_org_role(platform_db, org_id, ctx.user.id, "admin")
    brand = {k: getattr(payload, k) for k in ("brand_display_name", "brand_logo_url", "brand_primary_color")}
    if any(v for v in brand.values()) and not branding_service.allowed(platform_db, org_id):
        raise VhealthError(403, "plan_feature_required",
                           "Your plan doesn't include white-labelled sign-in and consent pages. Upgrade to use your own branding.",
                           details={"feature": "white_label"})
    if payload.name is not None:
        org.name = payload.name.strip()
    if payload.billing_country is not None:
        org.billing_country = payload.billing_country.upper()
    if payload.gstin is not None:
        organization_service.set_gstin(platform_db, org, payload.gstin)
    for key, value in brand.items():
        if value is not None:
            setattr(org, key, value.strip() or None)
    platform_db.commit()
    platform_db.refresh(org)
    _audit(platform_db, ctx, "org_updated", org.id, "organization", org.id,
           after={k: v for k, v in payload.model_dump().items() if v is not None})
    return _org_out(platform_db, org, ctx.user.id)


@router.get("/organizations/{org_id}/members")
def list_members(
    org_id: int,
    ctx=Depends(get_auth_context),
    platform_db: Session = Depends(get_platform_db),
):
    """Active members with email, name and role."""
    organization_service.require_org_role(platform_db, org_id, ctx.user.id, "viewer")
    members = organization_service.list_members(platform_db, org_id)
    users = {
        u.id: u
        for u in platform_db.query(User).filter(User.id.in_([m.user_id for m in members])).all()
    } if members else {}
    return [
        {
            "id": m.id, "org_id": m.org_id, "user_id": m.user_id,
            "email": users[m.user_id].email if m.user_id in users else None,
            "full_name": users[m.user_id].full_name if m.user_id in users else None,
            "role": m.role, "status": m.status,
            "joined_at": m.joined_at.isoformat() if m.joined_at else None,
        }
        for m in members
    ]


@router.post("/organizations/{org_id}/invites")
def invite_member(
    org_id: int,
    payload: InviteMemberRequest,
    ctx=Depends(get_auth_context),
    platform_db: Session = Depends(get_platform_db),
):
    """Invite someone (admin or owner); emails the link and also returns the token so the console can show it."""
    organization_service.require_org_role(platform_db, org_id, ctx.user.id, "admin")
    invite = organization_service.invite_member(platform_db, org_id, payload.email, payload.role, ctx.user.id)
    _audit(platform_db, ctx, "member_invited", org_id, "invite", invite.id, after={"role": invite.role})
    return {"id": invite.id, "email": invite.email, "role": invite.role, "token": invite._raw_token}


@router.get("/organizations/{org_id}/invites")
def list_invites(
    org_id: int,
    ctx=Depends(get_auth_context),
    platform_db: Session = Depends(get_platform_db),
):
    """Pending invites (admin or owner)."""
    organization_service.require_org_role(platform_db, org_id, ctx.user.id, "admin")
    return [
        {"id": i.id, "email": i.email, "role": i.role, "expires_at": i.expires_at.isoformat(),
         "created_at": i.created_at.isoformat() if i.created_at else None}
        for i in organization_service.list_pending_invites(platform_db, org_id)
    ]


@router.delete("/organizations/{org_id}/invites/{invite_id}", status_code=204)
def cancel_invite(
    org_id: int,
    invite_id: int,
    ctx=Depends(get_auth_context),
    platform_db: Session = Depends(get_platform_db),
):
    """Cancel a pending invite so its link stops working (admin or owner)."""
    organization_service.require_org_role(platform_db, org_id, ctx.user.id, "admin")
    organization_service.cancel_invite(platform_db, org_id, invite_id)
    _audit(platform_db, ctx, "invite_cancelled", org_id, "invite", invite_id)
    return Response(status_code=204)


@router.post("/organizations/invites/accept")
def accept_invite(
    payload: InviteAcceptRequest,
    ctx=Depends(get_auth_context),
    platform_db: Session = Depends(get_platform_db),
):
    """Accept an invite as the signed-in user (their verified email must match)."""
    member = organization_service.accept_invite(platform_db, payload.token, ctx.user)
    _audit(platform_db, ctx, "invite_accepted", member.org_id, "user", member.user_id, after={"role": member.role})
    return {"org_id": member.org_id, "user_id": member.user_id, "role": member.role}


@router.patch("/organizations/{org_id}/members/{user_id}")
def update_member_role(
    org_id: int,
    user_id: int,
    payload: UpdateMemberRoleRequest,
    ctx=Depends(get_auth_context),
    platform_db: Session = Depends(get_platform_db),
):
    """Change a member's role (admin or owner; never to or from owner)."""
    organization_service.require_org_role(platform_db, org_id, ctx.user.id, "admin")
    previous = organization_service.member_role(platform_db, org_id, user_id)
    member = organization_service.update_member_role(platform_db, org_id, user_id, payload.role)
    _audit(platform_db, ctx, "member_role_changed", org_id, "user", user_id,
           before={"role": previous}, after={"role": member.role})
    return {"user_id": member.user_id, "role": member.role}


@router.delete("/organizations/{org_id}/members/{user_id}")
def remove_member(
    org_id: int,
    user_id: int,
    ctx=Depends(get_auth_context),
    platform_db: Session = Depends(get_platform_db),
):
    """Remove a member (admin or owner; the owner can't be removed)."""
    organization_service.require_org_role(platform_db, org_id, ctx.user.id, "admin")
    previous = organization_service.member_role(platform_db, org_id, user_id)
    organization_service.remove_member(platform_db, org_id, user_id)
    _audit(platform_db, ctx, "member_removed", org_id, "user", user_id, before={"role": previous})
    return {"status": "removed"}


@router.post("/organizations/{org_id}/apps/{app_id}/rotate-secret")
def rotate_app_secret(
    org_id: int,
    app_id: int,
    ctx=Depends(get_auth_context),
    platform_db: Session = Depends(get_platform_db),
):
    """Give an app a new client secret, shown once (developer or above)."""
    organization_service.require_org_role(platform_db, org_id, ctx.user.id, "admin")
    app = organization_service.get_app(platform_db, app_id, org_id)
    app, raw_secret = organization_service.rotate_app_secret(platform_db, app)
    _audit(platform_db, ctx, "app_secret_rotated", org_id, "app", app.id)
    result = _app_out(app)
    result["client_secret"] = raw_secret
    return result


@router.get("/organizations/{org_id}/apps/{app_id}/authorizations")
def list_app_authorizations(
    org_id: int,
    app_id: int,
    ctx=Depends(get_auth_context),
    platform_db: Session = Depends(get_platform_db),
):
    """Users who authorized an app."""
    organization_service.require_org_role(platform_db, org_id, ctx.user.id, "viewer")
    organization_service.get_app(platform_db, app_id, org_id)
    auths = organization_service.list_app_authorizations(platform_db, app_id)
    return [
        {
            "id": a.id, "app_id": a.app_id, "user_id": a.user_id,
            "scopes": a.scopes_json or [],
            "granted_at": a.granted_at.isoformat() if a.granted_at else None,
        }
        for a in auths
    ]


@router.delete("/organizations/{org_id}/apps/{app_id}/authorizations/{user_id}")
def revoke_app_authorization(
    org_id: int,
    app_id: int,
    user_id: int,
    ctx=Depends(get_auth_context),
    platform_db: Session = Depends(get_platform_db),
):
    """Revoke one user's authorization of an app (developer or above)."""
    organization_service.require_org_role(platform_db, org_id, ctx.user.id, "admin")
    organization_service.get_app(platform_db, app_id, org_id)
    organization_service.revoke_app_authorization(platform_db, app_id, user_id)
    _audit(platform_db, ctx, "app_authorization_revoked", org_id, "app", app_id, after={"user_id": user_id})
    return {"status": "revoked"}


@router.get("/organizations/{org_id}/usage")
def get_org_usage(
    org_id: int,
    ctx=Depends(get_auth_context),
    platform_db: Session = Depends(get_platform_db),
):
    """This month's usage against the plan's limits."""
    from app.services import metering_service
    organization_service.require_org_role(platform_db, org_id, ctx.user.id, "viewer")
    return metering_service.get_org_usage_summary(platform_db, org_id)


@router.get("/organizations/{org_id}/support/tickets")
def list_org_tickets(
    org_id: int,
    status: str | None = None,
    from_users: bool = False,
    ctx=Depends(get_auth_context),
    platform_db: Session = Depends(get_platform_db),
):
    """The organization's own tickets to VHealth, or with ``from_users`` its apps' end users' tickets."""
    from app.services import support_service
    organization_service.require_org_role(platform_db, org_id, ctx.user.id, "viewer", allow_suspended=True)
    tickets = support_service.list_tickets(platform_db, org_id=org_id, status=status, from_end_users=from_users, limit=200)
    apps = dict(platform_db.query(DeveloperApp.id, DeveloperApp.name).filter(DeveloperApp.org_id == org_id))
    return [
        {
            "id": t.id, "public_id": t.public_id, "subject": t.subject,
            "status": t.status, "priority": t.priority, "category": t.category,
            "level": t.level, "app_name": apps.get(t.app_id),
            "created_at": t.created_at.isoformat() if t.created_at else None,
        }
        for t in tickets
    ]


@router.post("/organizations/{org_id}/support/tickets")
def create_org_ticket(
    org_id: int,
    payload: CreateTicketRequest,
    ctx=Depends(get_auth_context),
    platform_db: Session = Depends(get_platform_db),
):
    """Open a support ticket for the organization."""
    from app.services import support_service
    organization_service.require_org_role(platform_db, org_id, ctx.user.id, "viewer", allow_suspended=True)
    ticket = support_service.create_ticket(
        platform_db, ctx.user.id, payload.subject, payload.body,
        org_id=org_id, category=payload.category, priority=payload.priority,
    )
    return {"id": ticket.id, "public_id": ticket.public_id, "status": ticket.status}


class TicketReplyRequest(BaseModel):
    """A reply on a ticket; internal notes (end users' tickets only) are seen by the organization and VHealth staff."""
    body: str = Field(min_length=1, max_length=20000)
    is_internal_note: bool = False


class EscalateRequest(BaseModel):
    """Why VHealth support should take over; shown to staff only."""
    note: str = Field(default="", max_length=5000)


class TicketStatusRequest(BaseModel):
    """The new status of an end user's ticket."""
    status: Literal["open", "pending", "resolved", "closed"]


def _user_ticket_role(platform_db: Session, org_id: int, user_id: int, ticket) -> None:
    """Answering end users needs the developer role or higher; on its own tickets any member may write."""
    if ticket.app_id is not None:
        organization_service.require_org_role(platform_db, org_id, user_id, "developer", allow_suspended=True)


@router.get("/organizations/{org_id}/support/tickets/{ticket_id}")
def get_org_ticket(
    org_id: int,
    ticket_id: int,
    ctx=Depends(get_auth_context),
    platform_db: Session = Depends(get_platform_db),
):
    """One of the organization's tickets with the messages it may read (no VHealth internal notes)."""
    from app.services import support_service
    organization_service.require_org_role(platform_db, org_id, ctx.user.id, "viewer", allow_suspended=True)
    ticket = support_service.org_ticket(platform_db, org_id, ticket_id)
    return support_service.ticket_out(platform_db, ticket, "organization")


@router.post("/organizations/{org_id}/support/tickets/{ticket_id}/reply")
def reply_org_ticket(
    org_id: int,
    ticket_id: int,
    payload: TicketReplyRequest,
    ctx=Depends(get_auth_context),
    platform_db: Session = Depends(get_platform_db),
):
    """Answer an end user (as the organization) or write on the organization's own ticket (as the customer)."""
    from app.services import support_service
    organization_service.require_org_role(platform_db, org_id, ctx.user.id, "viewer", allow_suspended=True)
    ticket = support_service.org_ticket(platform_db, org_id, ticket_id)
    _user_ticket_role(platform_db, org_id, ctx.user.id, ticket)
    author = "organization" if ticket.app_id is not None else "customer"
    support_service.reply(platform_db, ticket, author, ctx.user, payload.body, payload.is_internal_note)
    platform_db.refresh(ticket)
    return support_service.ticket_out(platform_db, ticket, "organization")


@router.post("/organizations/{org_id}/support/tickets/{ticket_id}/escalate")
def escalate_org_ticket(
    org_id: int,
    ticket_id: int,
    payload: EscalateRequest,
    ctx=Depends(get_auth_context),
    platform_db: Session = Depends(get_platform_db),
):
    """Hand an end user's ticket to VHealth support (developer role or higher)."""
    from app.services import support_service
    organization_service.require_org_role(platform_db, org_id, ctx.user.id, "developer", allow_suspended=True)
    ticket = support_service.org_ticket(platform_db, org_id, ticket_id)
    if ticket.app_id is None:
        raise VhealthError(409, "not_escalatable", "Only end users' tickets can be escalated; this one already goes to VHealth")
    support_service.escalate(platform_db, ticket, ctx.user, payload.note)
    audit_service.record(platform_db, "user", ctx.user.id, "ticket_escalated", target_type="ticket",
                         target_id=ticket.id, org_id=org_id)
    return support_service.ticket_out(platform_db, ticket, "organization")


@router.post("/organizations/{org_id}/support/tickets/{ticket_id}/status")
def set_org_ticket_status(
    org_id: int,
    ticket_id: int,
    payload: TicketStatusRequest,
    ctx=Depends(get_auth_context),
    platform_db: Session = Depends(get_platform_db),
):
    """Resolve, close or reopen an end user's ticket while the organization handles it (developer role or higher)."""
    from app.services import support_service
    organization_service.require_org_role(platform_db, org_id, ctx.user.id, "developer", allow_suspended=True)
    ticket = support_service.org_ticket(platform_db, org_id, ticket_id)
    if ticket.level != "organization":
        raise VhealthError(409, "handled_by_platform", "VHealth support handles this ticket now")
    support_service.update_ticket_status(platform_db, ticket.id, payload.status, ctx.user.id)
    platform_db.refresh(ticket)
    return support_service.ticket_out(platform_db, ticket, "organization")


@router.post("/organizations/{org_id}/apps")
def create_app(
    org_id: int,
    payload: CreateAppRequest,
    ctx=Depends(get_auth_context),
    platform_db: Session = Depends(get_platform_db),
):
    """Register an OAuth app (developer or above; apps per organization is a plan limit). The secret is shown once."""
    organization_service.require_org_role(platform_db, org_id, ctx.user.id, "developer")
    # Apps per organization is a plan limit; existing apps over a lowered limit keep working.
    from app.services.entitlements_service import resolve_entitlements
    allowed = resolve_entitlements(platform_db, "organization", org_id).limits.get("apps")
    if allowed is not None:
        current = platform_db.query(DeveloperApp).filter(
            DeveloperApp.org_id == org_id, DeveloperApp.status == "active"
        ).count()
        if current >= allowed:
            raise VhealthError(
                403, "plan_limit_reached",
                f"Your plan allows {allowed} app{'s' if allowed != 1 else ''} per organization. Upgrade to add more.",
                details={"limit": "apps", "allowed": allowed, "current": current},
            )
    app, raw_secret = organization_service.create_app(
        platform_db, org_id, ctx.user.id, payload.name,
        payload.redirect_uris, payload.scopes, payload.is_public, payload.description,
    )
    _audit(platform_db, ctx, "app_created", org_id, "app", app.id,
           after={"scopes": app.scopes_json or [], "is_public": app.is_public})
    result = _app_out(app)
    result["client_secret"] = raw_secret  # shown once
    return result


@router.get("/organizations/{org_id}/apps")
def list_apps(
    org_id: int,
    ctx=Depends(get_auth_context),
    platform_db: Session = Depends(get_platform_db),
):
    """The organization's apps."""
    organization_service.require_org_role(platform_db, org_id, ctx.user.id, "viewer")
    apps = organization_service.list_apps(platform_db, org_id)
    return [_app_out(a) for a in apps]


@router.get("/organizations/{org_id}/apps/{app_id}")
def get_app(
    org_id: int,
    app_id: int,
    ctx=Depends(get_auth_context),
    platform_db: Session = Depends(get_platform_db),
):
    """One app."""
    organization_service.require_org_role(platform_db, org_id, ctx.user.id, "viewer")
    app = organization_service.get_app(platform_db, app_id, org_id)
    return _app_out(app)


@router.patch("/organizations/{org_id}/apps/{app_id}")
def update_app(
    org_id: int,
    app_id: int,
    payload: UpdateAppRequest,
    ctx=Depends(get_auth_context),
    platform_db: Session = Depends(get_platform_db),
):
    """Edit an app (developer or above)."""
    organization_service.require_org_role(platform_db, org_id, ctx.user.id, "developer")
    app = organization_service.get_app(platform_db, app_id, org_id)
    app = organization_service.update_app(
        platform_db, app, payload.name, payload.description,
        payload.redirect_uris, payload.scopes, payload.logo_url, payload.is_public,
    )
    _audit(platform_db, ctx, "app_updated", org_id, "app", app.id,
           after={k: v for k, v in payload.model_dump().items() if v is not None and k != "description"})
    return _app_out(app)


@router.post("/organizations/{org_id}/apps/{app_id}/disable")
def disable_app(
    org_id: int,
    app_id: int,
    ctx=Depends(get_auth_context),
    platform_db: Session = Depends(get_platform_db),
):
    """Disable an app: its tokens stop working (developer or above)."""
    organization_service.require_org_role(platform_db, org_id, ctx.user.id, "admin")
    app = organization_service.get_app(platform_db, app_id, org_id)
    app = organization_service.disable_app(platform_db, app)
    _audit(platform_db, ctx, "app_disabled", org_id, "app", app.id)
    return _app_out(app)