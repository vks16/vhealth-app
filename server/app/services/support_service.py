"""Support tickets: create, reply, change status, assign and list. Payment tickets are opened by order_service.

Two levels: an end user's ticket about an app goes to the organization behind the app
(``level="organization"``), which answers it in the console or escalates it to VHealth staff
(``level="platform"``). Developers' own tickets, and payment tickets, are platform tickets from the start.
"""
from __future__ import annotations

import secrets
from datetime import datetime, timezone

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.errors import VhealthError
from app.core.rate_limit import rate_limiter
from app.core.security import ensure_utc
from app.models.oauth import DeveloperApp
from app.models.organization import Organization, OrganizationMember
from app.models.platform import User
from app.services import email_service
from app.models.support import (
    SupportTicket, SupportTicketMessage, SupportTicketEvent,
)


def _generate_public_id() -> str:
    """A short ticket reference shown to people, e.g. VH-2026-4DC496."""
    now = datetime.now(timezone.utc)
    return f"VH-{now.year}-{secrets.token_hex(3).upper()}"


def create_ticket(
    platform_db: Session,
    requester_user_id: int,
    subject: str,
    body: str,
    org_id: int | None = None,
    app_id: int | None = None,
    subscription_id: int | None = None,
    category: str = "general",
    priority: str = "normal",
    channel: str = "console",
    level: str = "platform",
) -> SupportTicket:
    """Open a ticket with its first message (from the requester) and a created event. Commits."""
    ticket = SupportTicket(
        public_id=_generate_public_id(),
        requester_user_id=requester_user_id,
        org_id=org_id,
        app_id=app_id,
        subscription_id=subscription_id,
        subject=subject,
        category=category,
        priority=priority,
        status="open",
        channel=channel,
        level=level,
    )
    platform_db.add(ticket)
    platform_db.flush()

    msg = SupportTicketMessage(
        ticket_id=ticket.id,
        author_type="customer",
        author_user_id=requester_user_id,
        body_text=body,
    )
    platform_db.add(msg)

    event = SupportTicketEvent(
        ticket_id=ticket.id,
        actor_user_id=requester_user_id,
        event_type="created",
        new_value_json={"status": "open", "priority": priority},
    )
    platform_db.add(event)
    platform_db.commit()
    platform_db.refresh(ticket)
    return ticket


def add_message(
    platform_db: Session,
    ticket_id: int,
    author_type: str,
    author_user_id: int | None,
    body: str,
    is_internal_note: bool = False,
) -> SupportTicketMessage:
    """Add a message to a ticket (customer or agent; internal notes hidden from customers). Records the first agent response time."""
    ticket = platform_db.query(SupportTicket).filter(SupportTicket.id == ticket_id).first()
    if ticket is None:
        raise VhealthError(404, "not_found", "Ticket not found")
    msg = SupportTicketMessage(
        ticket_id=ticket_id,
        author_type=author_type,
        author_user_id=author_user_id,
        body_text=body,
        is_internal_note=is_internal_note,
    )
    platform_db.add(msg)
    # Update first_responded_at if first agent reply
    if author_type == "agent" and ticket.first_responded_at is None:
        ticket.first_responded_at = datetime.now(timezone.utc)
    platform_db.commit()
    platform_db.refresh(msg)
    return msg


def update_ticket_status(
    platform_db: Session,
    ticket_id: int,
    new_status: str,
    actor_user_id: int | None = None,
) -> SupportTicket:
    """Change a ticket's status (open, pending, resolved, closed) and record the change."""
    ticket = platform_db.query(SupportTicket).filter(SupportTicket.id == ticket_id).first()
    if ticket is None:
        raise VhealthError(404, "not_found", "Ticket not found")
    old_status = ticket.status
    ticket.status = new_status
    if new_status == "resolved":
        ticket.resolved_at = datetime.now(timezone.utc)
    elif new_status == "closed":
        ticket.closed_at = datetime.now(timezone.utc)
    event = SupportTicketEvent(
        ticket_id=ticket_id,
        actor_user_id=actor_user_id,
        event_type="status_changed",
        old_value_json={"status": old_status},
        new_value_json={"status": new_status},
    )
    platform_db.add(event)
    platform_db.commit()
    platform_db.refresh(ticket)
    return ticket


def assign_ticket(
    platform_db: Session,
    ticket_id: int,
    assignee_user_id: int | None,
    actor_user_id: int | None = None,
) -> SupportTicket:
    """Assign a ticket to an agent (or unassign) and record the change."""
    ticket = platform_db.query(SupportTicket).filter(SupportTicket.id == ticket_id).first()
    if ticket is None:
        raise VhealthError(404, "not_found", "Ticket not found")
    old_assignee = ticket.assignee_user_id
    ticket.assignee_user_id = assignee_user_id
    event = SupportTicketEvent(
        ticket_id=ticket_id,
        actor_user_id=actor_user_id,
        event_type="assigned",
        old_value_json={"assignee": old_assignee},
        new_value_json={"assignee": assignee_user_id},
    )
    platform_db.add(event)
    platform_db.commit()
    platform_db.refresh(ticket)
    return ticket


def get_ticket(platform_db: Session, ticket_id: int) -> SupportTicket:
    """One ticket; 404 if it doesn't exist."""
    ticket = platform_db.query(SupportTicket).filter(SupportTicket.id == ticket_id).first()
    if ticket is None:
        raise VhealthError(404, "not_found", "Ticket not found")
    return ticket


def list_tickets(
    platform_db: Session,
    org_id: int | None = None,
    requester_user_id: int | None = None,
    status: str | None = None,
    assignee_user_id: int | None = None,
    limit: int = 50,
    offset: int = 0,
    level: str | None = None,
    from_end_users: bool | None = None,
) -> list[SupportTicket]:
    """Tickets filtered by organization, requester, status, assignee, level, or whether end users raised
    them (``from_end_users``: tickets about an app), newest first."""
    q = platform_db.query(SupportTicket)
    if level is not None:
        q = q.filter(SupportTicket.level == level)
    if from_end_users is not None:
        q = q.filter(SupportTicket.app_id.is_not(None) if from_end_users else SupportTicket.app_id.is_(None))
    if org_id is not None:
        q = q.filter(SupportTicket.org_id == org_id)
    if requester_user_id is not None:
        q = q.filter(SupportTicket.requester_user_id == requester_user_id)
    if status is not None:
        q = q.filter(SupportTicket.status == status)
    if assignee_user_id is not None:
        q = q.filter(SupportTicket.assignee_user_id == assignee_user_id)
    return q.order_by(SupportTicket.created_at.desc(), SupportTicket.id.desc()).offset(offset).limit(limit).all()

# --- Two levels: end users -> organization -> platform ---

# Organization roles emailed about end users' tickets.
SUPPORT_ROLES = ("owner", "admin")
# Statuses an organization may set on its end users' tickets (while it still handles them).
ORG_STATUSES = ("open", "pending", "resolved", "closed")
# Who reads a ticket: the person who raised it, the organization behind it, or VHealth staff.
VIEWERS = ("requester", "organization", "platform")


def admin_recipients() -> list[str]:
    """PLATFORM_ADMIN_EMAILS, else REPORT_EMAIL: who hears about payments and escalated tickets."""
    settings = get_settings()
    return [e.strip() for e in settings.platform_admin_emails.split(",") if e.strip()] \
        or ([settings.report_email.strip()] if settings.report_email.strip() else [])


def _org_contacts(platform_db: Session, org_id: int) -> list[str]:
    """Email addresses of the organization's active owners and admins."""
    rows = (platform_db.query(User.email)
            .join(OrganizationMember, OrganizationMember.user_id == User.id)
            .filter(OrganizationMember.org_id == org_id, OrganizationMember.status == "active",
                    OrganizationMember.role.in_(SUPPORT_ROLES)))
    return [email for (email,) in rows]


def requester_link(ticket: SupportTicket) -> str:
    """Where the person who raised the ticket reads and answers it: the account page for end users, else the console."""
    settings = get_settings()
    if ticket.app_id:
        return f"{settings.account_base_url}/account/support/{ticket.public_id}"
    return f"{settings.console_base_url}/support/{ticket.id}?org={ticket.org_id}"


def _console_link(ticket: SupportTicket) -> str:
    """The ticket in the developer console, for the organization's members."""
    return f"{get_settings().console_base_url}/support/{ticket.id}?org={ticket.org_id}"


def open_app_ticket(platform_db: Session, user: User, app: DeveloperApp, subject: str, body: str,
                    channel: str) -> SupportTicket:
    """An end user's ticket to the organization behind ``app``; emails its owners and admins.

    ``channel`` is "account" (the hosted account page) or "api" (the app, with the user's app token).
    Raises VhealthError(429) after 10 tickets in an hour and (404) for a disabled app.
    """
    if app.status != "active":
        raise VhealthError(404, "not_found", "App not found")
    rate_limiter.check(f"app_ticket:{user.id}", 10, 3600)
    ticket = create_ticket(platform_db, user.id, subject.strip()[:500], body, org_id=app.org_id, app_id=app.id,
                           channel=channel, level="organization")
    for to in _org_contacts(platform_db, app.org_id):
        email_service.queue_email(
            platform_db, to, f"[{ticket.public_id}] New support request about {app.name}: {ticket.subject}",
            f"{user.email} wrote about {app.name}:\n\n{body}\n\nAnswer it in the console: {_console_link(ticket)}",
            template="ticket_new")
    return ticket


def _visible(message: SupportTicketMessage, viewer: str) -> bool:
    """Internal notes: staff see all; an organization sees its own; the person who raised the ticket sees none."""
    if not message.is_internal_note or viewer == "platform":
        return True
    return viewer == "organization" and message.author_type == "organization"


def ticket_out(platform_db: Session, ticket: SupportTicket, viewer: str) -> dict:
    """A ticket and the messages ``viewer`` may read (see VIEWERS). The requester's email is shown to the
    organization and staff only; authors are labelled "customer", "organization" or "agent" (VHealth)."""
    org = platform_db.get(Organization, ticket.org_id) if ticket.org_id else None
    app = platform_db.get(DeveloperApp, ticket.app_id) if ticket.app_id else None
    messages = [m for m in platform_db.query(SupportTicketMessage)
                .filter(SupportTicketMessage.ticket_id == ticket.id)
                .order_by(SupportTicketMessage.created_at, SupportTicketMessage.id) if _visible(m, viewer)]
    emails = {} if viewer == "requester" else dict(platform_db.query(User.id, User.email).filter(
        User.id.in_({m.author_user_id for m in messages if m.author_user_id} | {ticket.requester_user_id})))
    return {
        "id": ticket.id, "public_id": ticket.public_id, "subject": ticket.subject,
        "status": ticket.status, "priority": ticket.priority, "category": ticket.category,
        "level": ticket.level, "channel": ticket.channel,
        "from_end_user": ticket.app_id is not None,
        "escalated_at": ensure_utc(ticket.escalated_at).isoformat() if ticket.escalated_at else None,
        "org_id": ticket.org_id, "org_name": org.name if org else None,
        "app_id": ticket.app_id, "app_name": app.name if app else None,
        "requester_email": emails.get(ticket.requester_user_id),
        "created_at": ensure_utc(ticket.created_at).isoformat() if ticket.created_at else None,
        "messages": [{
            "id": m.id, "author_type": m.author_type, "author_email": emails.get(m.author_user_id),
            "body_text": m.body_text, "is_internal_note": m.is_internal_note,
            "created_at": ensure_utc(m.created_at).isoformat() if m.created_at else None,
        } for m in messages],
    }


def reply(platform_db: Session, ticket: SupportTicket, author_type: str, author: User, body: str,
          is_internal_note: bool = False) -> SupportTicketMessage:
    """Add a message and tell the other side by email.

    ``author_type``: "customer" (whoever raised it; reopens a resolved or closed ticket and, at the
    organization level, emails the organization), "organization" or "agent" (emails the requester unless
    it's an internal note). Customers can't write internal notes.
    """
    internal = is_internal_note and author_type != "customer"
    msg = add_message(platform_db, ticket.id, author_type, author.id, body, is_internal_note=internal)
    if author_type == "customer":
        if ticket.status in ("resolved", "closed"):
            update_ticket_status(platform_db, ticket.id, "open", author.id)
        if ticket.level == "organization":
            for to in _org_contacts(platform_db, ticket.org_id):
                email_service.queue_email(
                    platform_db, to, f"[{ticket.public_id}] New reply: {ticket.subject}",
                    f"{author.email} replied:\n\n{body}\n\nAnswer it in the console: {_console_link(ticket)}",
                    template="ticket_reply")
    elif not internal:
        requester = platform_db.get(User, ticket.requester_user_id)
        org = platform_db.get(Organization, ticket.org_id) if ticket.org_id else None
        who = org.name if author_type == "organization" and org else "VHealth support"
        if requester is not None and requester.id != author.id:
            email_service.queue_email(
                platform_db, requester.email, f"[{ticket.public_id}] {who} replied: {ticket.subject}",
                f"{who} replied to your request {ticket.public_id}:\n\n{body}\n\n"
                f"Read the conversation and answer: {requester_link(ticket)}",
                template="ticket_reply")
    return msg


def escalate(platform_db: Session, ticket: SupportTicket, actor: User, note: str = "") -> SupportTicket:
    """An organization hands an end user's ticket to VHealth staff: level "platform", reopened, an
    internal note with ``note`` for staff, an "escalated" event, and an email to the platform admins.

    Raises VhealthError(409, "already_escalated") when staff already handle it.
    """
    if ticket.level != "organization":
        raise VhealthError(409, "already_escalated", "VHealth support already handles this ticket")
    ticket.level, ticket.escalated_at, ticket.status = "platform", datetime.now(timezone.utc), "open"
    platform_db.add(SupportTicketEvent(ticket_id=ticket.id, actor_user_id=actor.id, event_type="escalated",
                                       old_value_json={"level": "organization"}, new_value_json={"level": "platform"}))
    platform_db.commit()
    if note.strip():
        add_message(platform_db, ticket.id, "organization", actor.id, note.strip(), is_internal_note=True)
    org = platform_db.get(Organization, ticket.org_id)
    for to in admin_recipients():
        email_service.queue_email(
            platform_db, to, f"[{ticket.public_id}] Escalated by {org.name if org else 'an organization'}: {ticket.subject}",
            f"{actor.email} escalated an end user's ticket to VHealth support."
            + (f"\n\nTheir note:\n{note.strip()}" if note.strip() else "")
            + f"\n\nOpen it: {get_settings().admin_base_url}/tickets/{ticket.id}",
            template="ticket_escalated")
    platform_db.refresh(ticket)
    return ticket


def org_ticket(platform_db: Session, org_id: int, ticket_id: int) -> SupportTicket:
    """The organization's ticket with this id (its end users' or its own), or 404."""
    ticket = platform_db.query(SupportTicket).filter(SupportTicket.id == ticket_id, SupportTicket.org_id == org_id).first()
    if ticket is None:
        raise VhealthError(404, "not_found", "Ticket not found")
    return ticket


def requester_ticket(platform_db: Session, user_id: int, public_id: str, app_id: int | None = None) -> SupportTicket:
    """An end user's own ticket to an app's organization by its reference (limited to ``app_id`` for app tokens), or 404."""
    q = platform_db.query(SupportTicket).filter(SupportTicket.public_id == public_id,
                                                SupportTicket.requester_user_id == user_id,
                                                SupportTicket.app_id.is_not(None))
    if app_id is not None:
        q = q.filter(SupportTicket.app_id == app_id)
    ticket = q.first()
    if ticket is None:
        raise VhealthError(404, "not_found", "Ticket not found")
    return ticket


def requester_tickets(platform_db: Session, user_id: int, app_id: int | None = None) -> list[dict]:
    """An end user's tickets to apps' organizations, newest first (one app's for app tokens)."""
    q = (platform_db.query(SupportTicket, DeveloperApp.name)
         .join(DeveloperApp, DeveloperApp.id == SupportTicket.app_id)
         .filter(SupportTicket.requester_user_id == user_id))
    if app_id is not None:
        q = q.filter(SupportTicket.app_id == app_id)
    return [{"public_id": t.public_id, "subject": t.subject, "status": t.status, "app_name": name,
             "created_at": ensure_utc(t.created_at).isoformat() if t.created_at else None}
            for t, name in q.order_by(SupportTicket.created_at.desc(), SupportTicket.id.desc()).limit(100)]
