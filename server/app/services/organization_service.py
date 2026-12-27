"""Organizations, members, invites and developer apps. Role checks live here (``require_org_role``)."""
from __future__ import annotations

import re
import secrets

from sqlalchemy.orm import Session

from app.core import gst
from app.core.errors import VhealthError
from app.core.security import ensure_utc, sha256_hex, utcnow
from app.models.organization import Organization, OrganizationInvite, OrganizationMember
from app.models.oauth import DeveloperApp
from app.models.platform import User
from app.services import account_emails, identity_service


def _slugify(name: str) -> str:
    """A URL-friendly slug from a name (lower-case, dashes)."""
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    return slug[:80] or "org"


# Who may buy and pay for the organization's plan: any of these roles, not developers or viewers.
BILLING_ROLES = ("owner", "admin", "billing")


def create_organization(platform_db: Session, user: User, name: str, billing_country: str = "IN",
                        gstin: str | None = None) -> Organization:
    """Create an organization with ``user`` as its owner (email must be verified).

    Args:
        billing_country: two-letter code; IN is billed in INR with GST, anything else in USD.
        gstin: optional GST number for Indian businesses, printed on invoices.
    """
    identity_service.require_verified_email(user)
    slug = _slugify(name)
    # Ensure unique slug
    existing = platform_db.query(Organization).filter(Organization.slug == slug).first()
    if existing:
        slug = f"{slug}-{secrets.token_hex(4)}"

    org = Organization(
        name=name.strip(),
        slug=slug,
        billing_country=billing_country,
        status="active",
        created_by=user.id,
    )
    platform_db.add(org)
    platform_db.flush()

    member = OrganizationMember(
        org_id=org.id,
        user_id=user.id,
        role="owner",
        status="active",
    )
    platform_db.add(member)
    platform_db.commit()
    platform_db.refresh(org)
    if gstin:
        set_gstin(platform_db, org, gstin)
    return org


def org_gstin(platform_db: Session, org_id: int) -> str | None:
    """The organization's GST number, kept on its billing account (None if not given)."""
    from app.models.billing import BillingAccount
    ba = platform_db.query(BillingAccount).filter(
        BillingAccount.owner_type == "organization", BillingAccount.owner_id == org_id).first()
    return ba.tax_id if ba else None


def set_gstin(platform_db: Session, org: Organization, gstin: str | None) -> None:
    """Store (or clear, with blank) the organization's GST number on its billing account.

    Raises:
        VhealthError(422, "invalid_gstin"): not a valid GSTIN (format, check digit, state code; app/core/gst.py),
            or the organization isn't billed in India.
    """
    from app.models.billing import BillingAccount
    from app.services import billing_service
    value = (gstin or "").strip().upper() or None
    if value and org.billing_country != "IN":
        raise VhealthError(422, "invalid_gstin", "A GSTIN is only for organizations billed in India")
    problem = gst.gstin_problem(value) if value else None
    if problem:
        raise VhealthError(422, "invalid_gstin", f"That GSTIN isn't valid ({problem}). It is 15 characters, like 27ABCDE1234F1Z0")
    ba = platform_db.query(BillingAccount).filter(
        BillingAccount.owner_type == "organization", BillingAccount.owner_id == org.id).first()
    if ba is None:
        if value is None:
            return
        ba = billing_service.create_billing_account(platform_db, "organization", org.id, "manual", country=org.billing_country)
    ba.tax_id = value
    platform_db.commit()


def get_org(platform_db: Session, org_id: int, user_id: int) -> Organization:
    """An organization the user belongs to; 404 if it doesn't exist, 403 if they aren't a member."""
    org = platform_db.query(Organization).filter(
        Organization.id == org_id, Organization.deleted_at.is_(None)
    ).first()
    if org is None:
        raise VhealthError(404, "not_found", "Organization not found")
    member = platform_db.query(OrganizationMember).filter(
        OrganizationMember.org_id == org_id,
        OrganizationMember.user_id == user_id,
        OrganizationMember.status == "active",
    ).first()
    if member is None:
        raise VhealthError(403, "forbidden", "Not a member of this organization")
    return org


def list_orgs(platform_db: Session, user_id: int) -> list[Organization]:
    """Organizations the user is an active member of."""
    members = platform_db.query(OrganizationMember).filter(
        OrganizationMember.user_id == user_id,
        OrganizationMember.status == "active",
    ).all()
    org_ids = [m.org_id for m in members]
    if not org_ids:
        return []
    return platform_db.query(Organization).filter(
        Organization.id.in_(org_ids), Organization.deleted_at.is_(None)
    ).all()


def require_org_role(
    platform_db: Session, org_id: int, user_id: int, min_role: str, allow_suspended: bool = False
) -> OrganizationMember:
    """Membership + role check. A suspended org is refused unless allow_suspended (support, billing)."""
    if not allow_suspended:
        org = platform_db.query(Organization).filter(Organization.id == org_id).first()
        if org is not None and org.status == "suspended":
            raise VhealthError(403, "org_suspended", "This organization is suspended. Contact support.")
    member = platform_db.query(OrganizationMember).filter(
        OrganizationMember.org_id == org_id,
        OrganizationMember.user_id == user_id,
        OrganizationMember.status == "active",
    ).first()
    if member is None:
        raise VhealthError(403, "forbidden", "Not a member of this organization")
    if min_role == "billing":  # not a rank: developers can't buy, billing members can
        if member.role not in BILLING_ROLES:
            raise VhealthError(403, "forbidden", "Only the owner, admins and billing members can manage billing")
        return member
    role_rank = {"viewer": 0, "billing": 1, "developer": 2, "admin": 3, "owner": 4}
    if role_rank.get(member.role, 0) < role_rank.get(min_role, 0):
        raise VhealthError(403, "forbidden", f"Requires {min_role} role or higher")
    return member


def invite_member(platform_db: Session, org_id: int, email: str, role: str, invited_by: int) -> OrganizationInvite:
    """Invite an email address to the organization with a role and email them the link.

    Replaces a pending invite to the same address. Raises VhealthError(409, "already_member") or
    (422) for an invalid role (owner is never invited).
    """
    import secrets
    org = platform_db.query(Organization).filter(Organization.id == org_id).first()
    if org is None:
        raise VhealthError(404, "not_found", "Organization not found")
    email = email.strip().lower()
    already = (
        platform_db.query(OrganizationMember)
        .join(User, User.id == OrganizationMember.user_id)
        .filter(OrganizationMember.org_id == org_id, OrganizationMember.status == "active", User.email == email)
        .first()
    )
    if already is not None:
        raise VhealthError(409, "already_member", f"{email} is already a member of this organization")
    # A new invite replaces any pending one for the same address (only the latest link works).
    platform_db.query(OrganizationInvite).filter(
        OrganizationInvite.org_id == org_id,
        OrganizationInvite.email == email,
        OrganizationInvite.accepted_at.is_(None),
    ).delete(synchronize_session=False)
    raw_token = secrets.token_urlsafe(32)
    invite = OrganizationInvite(
        org_id=org_id,
        email=email,
        role=role,
        token_hash=sha256_hex(raw_token),
        expires_at=utcnow() + __import__("datetime").timedelta(days=7),
        invited_by=invited_by,
    )
    platform_db.add(invite)
    platform_db.commit()
    platform_db.refresh(invite)
    inviter = platform_db.query(User).filter(User.id == invited_by).first()
    account_emails.queue_invite_email(
        platform_db, invite.email, org.name, inviter.full_name if inviter else "", role, raw_token
    )
    # Returned to the inviter too, so the console can offer a share link.
    invite._raw_token = raw_token  # type: ignore[attr-defined]
    return invite


def list_members(platform_db: Session, org_id: int) -> list[OrganizationMember]:
    """Active members of an organization."""
    return platform_db.query(OrganizationMember).filter(
        OrganizationMember.org_id == org_id,
        OrganizationMember.status == "active",
    ).order_by(OrganizationMember.joined_at.desc()).all()


def list_pending_invites(platform_db: Session, org_id: int) -> list[OrganizationInvite]:
    """Invites not yet accepted and not expired."""
    now = utcnow()
    invites = platform_db.query(OrganizationInvite).filter(
        OrganizationInvite.org_id == org_id,
        OrganizationInvite.accepted_at.is_(None),
    ).order_by(OrganizationInvite.id.desc()).all()
    return [i for i in invites if ensure_utc(i.expires_at) > now]


def cancel_invite(platform_db: Session, org_id: int, invite_id: int) -> None:
    """Delete a pending invite; its link stops working."""
    invite = platform_db.query(OrganizationInvite).filter(
        OrganizationInvite.id == invite_id,
        OrganizationInvite.org_id == org_id,
        OrganizationInvite.accepted_at.is_(None),
    ).first()
    if invite is None:
        raise VhealthError(404, "not_found", "Invite not found or already used")
    platform_db.delete(invite)
    platform_db.commit()


def accept_invite(platform_db: Session, token: str, user: User) -> OrganizationMember:
    """Accept an invite for the signed-in user (their verified email must match). Returns the membership.

    Raises VhealthError(404) bad or expired token, (403) email mismatch or unverified.
    """
    invite = platform_db.query(OrganizationInvite).filter(
        OrganizationInvite.token_hash == sha256_hex(token),
        OrganizationInvite.accepted_at.is_(None),
    ).first()
    if invite is None:
        raise VhealthError(404, "not_found", "Invite not found or already used")
    if invite.expires_at and ensure_utc(invite.expires_at) < utcnow():
        raise VhealthError(410, "expired", "Invite has expired")
    # The invite belongs to the address it was sent to, not to whoever holds the link.
    if user.email.strip().lower() != invite.email.strip().lower():
        raise VhealthError(
            403, "invite_email_mismatch",
            f"This invite is for {invite.email}. Sign in with that address to accept it.",
        )
    identity_service.require_verified_email(user)

    member = platform_db.query(OrganizationMember).filter(
        OrganizationMember.org_id == invite.org_id,
        OrganizationMember.user_id == user.id,
    ).first()
    if member is not None and member.status == "active":
        raise VhealthError(409, "already_member", "Already a member of this organization")
    if member is not None:
        # Re-joining after being removed: reuse the row (unique org_id + user_id).
        member.role, member.status = invite.role, "active"
        member.invited_by, member.joined_at = invite.invited_by, utcnow()
    else:
        member = OrganizationMember(
            org_id=invite.org_id,
            user_id=user.id,
            role=invite.role,
            status="active",
            invited_by=invite.invited_by,
            joined_at=utcnow(),
        )
        platform_db.add(member)
    invite.accepted_at = utcnow()
    platform_db.commit()
    platform_db.refresh(member)
    return member


def member_role(platform_db: Session, org_id: int, user_id: int) -> str | None:
    """The user's role in the organization (owner, admin, developer, billing, viewer), or None."""
    member = platform_db.query(OrganizationMember).filter(
        OrganizationMember.org_id == org_id,
        OrganizationMember.user_id == user_id,
        OrganizationMember.status == "active",
    ).first()
    return member.role if member else None


def update_member_role(platform_db: Session, org_id: int, target_user_id: int, new_role: str) -> OrganizationMember:
    """Change a member's role (never to or from owner)."""
    member = platform_db.query(OrganizationMember).filter(
        OrganizationMember.org_id == org_id,
        OrganizationMember.user_id == target_user_id,
        OrganizationMember.status == "active",
    ).first()
    if member is None:
        raise VhealthError(404, "not_found", "Member not found")
    if member.role == "owner":
        raise VhealthError(400, "cannot_change_owner", "Cannot change the owner's role directly")
    member.role = new_role
    platform_db.commit()
    platform_db.refresh(member)
    return member


def remove_member(platform_db: Session, org_id: int, target_user_id: int) -> None:
    """Remove a member (the owner can't be removed)."""
    member = platform_db.query(OrganizationMember).filter(
        OrganizationMember.org_id == org_id,
        OrganizationMember.user_id == target_user_id,
        OrganizationMember.status == "active",
    ).first()
    if member is None:
        raise VhealthError(404, "not_found", "Member not found")
    if member.role == "owner":
        raise VhealthError(400, "cannot_remove_owner", "Cannot remove the organization owner")
    member.status = "removed"
    platform_db.commit()


def rotate_app_secret(platform_db: Session, app: DeveloperApp) -> tuple[DeveloperApp, str]:
    """Give an app a new client secret; returns (app, the new secret shown once)."""
    raw_secret = f"vhs_{secrets.token_urlsafe(32)}"
    app.client_secret_hash = sha256_hex(raw_secret)
    platform_db.commit()
    platform_db.refresh(app)
    return app, raw_secret


def revoke_app_authorization(platform_db: Session, app_id: int, user_id: int) -> None:
    """Revoke one user's authorization of an app and its refresh tokens."""
    from app.models.oauth import AppAuthorization, OAuthRefreshToken
    auth = platform_db.query(AppAuthorization).filter(
        AppAuthorization.app_id == app_id,
        AppAuthorization.user_id == user_id,
    ).first()
    if auth is None:
        raise VhealthError(404, "not_found", "Authorization not found")
    auth.revoked_at = utcnow()
    platform_db.query(OAuthRefreshToken).filter(
        OAuthRefreshToken.app_id == app_id,
        OAuthRefreshToken.user_id == user_id,
        OAuthRefreshToken.revoked_at.is_(None),
    ).update({"revoked_at": utcnow()})
    platform_db.commit()


def create_app(
    platform_db: Session,
    org_id: int,
    created_by: int,
    name: str,
    redirect_uris: list[str],
    scopes: list[str],
    is_public: bool = False,
    description: str | None = None,
) -> tuple[DeveloperApp, str]:
    """Register an OAuth app for the organization. Returns (app, client secret shown once).

    Redirect URIs must be https (or localhost) and scopes must be known; apps-per-organization is a plan limit.
    """
    from app.services.oauth_service import register_app
    return register_app(
        platform_db, org_id, created_by, name, redirect_uris, scopes, is_public, description
    )


def list_apps(platform_db: Session, org_id: int) -> list[DeveloperApp]:
    """The organization's apps."""
    return platform_db.query(DeveloperApp).filter(
        DeveloperApp.org_id == org_id
    ).order_by(DeveloperApp.created_at.desc()).all()


def get_app(platform_db: Session, app_id: int, org_id: int) -> DeveloperApp:
    """One of the organization's apps; 404 otherwise."""
    app = platform_db.query(DeveloperApp).filter(
        DeveloperApp.id == app_id, DeveloperApp.org_id == org_id
    ).first()
    if app is None:
        raise VhealthError(404, "not_found", "App not found")
    return app


def update_app(
    platform_db: Session,
    app: DeveloperApp,
    name: str | None = None,
    description: str | None = None,
    redirect_uris: list[str] | None = None,
    scopes: list[str] | None = None,
    logo_url: str | None = None,
    is_public: bool | None = None,
) -> DeveloperApp:
    """Edit an app's name, description, redirect URIs, scopes, logo or public flag (validated as on create)."""
    if name is not None:
        app.name = name.strip()
    if description is not None:
        app.description = description
    if redirect_uris is not None:
        app.redirect_uris_json = redirect_uris
    if scopes is not None:
        app.scopes_json = scopes
    if logo_url is not None:
        app.logo_url = logo_url
    if is_public is not None:
        app.is_public = is_public
    platform_db.commit()
    platform_db.refresh(app)
    return app


def disable_app(platform_db: Session, app: DeveloperApp) -> DeveloperApp:
    """Disable an app: its tokens stop working."""
    app.status = "disabled"
    platform_db.commit()
    platform_db.refresh(app)
    return app


def list_app_authorizations(platform_db: Session, app_id: int) -> list:
    """Users who authorized an app, with scopes and dates."""
    from app.models.oauth import AppAuthorization
    return platform_db.query(AppAuthorization).filter(
        AppAuthorization.app_id == app_id,
        AppAuthorization.revoked_at.is_(None),
    ).all()