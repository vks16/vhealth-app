"""Platform admin support API (/api/v1/platform/support): the ticket inbox, replies, assignment, status and attachments."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import get_platform_db, require_platform_role
from app.services import support_service

router = APIRouter(prefix="/platform/support", tags=["platform-support"])


class ReplyRequest(BaseModel):
    """A reply to the customer, or an internal note."""
    body: str = Field(min_length=1)
    is_internal_note: bool = False


class AssignRequest(BaseModel):
    """The agent to assign (None to unassign)."""
    assignee_user_id: int | None = None


class StatusRequest(BaseModel):
    """The new ticket status."""
    status: str


@router.get("/tickets")
def list_tickets(
    status: str | None = None,
    assignee_user_id: int | None = None,
    level: str = Query("platform", pattern="^(platform|organization|all)$"),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    ctx=Depends(require_platform_role("platform_support")),
    platform_db: Session = Depends(get_platform_db),
):
    """Tickets, newest first, with requester email and any payment's order status.

    ``level`` defaults to "platform" (VHealth's inbox: developers' tickets, payments and escalations);
    "organization" lists end users' tickets organizations are still answering; "all" both.
    """
    from app.models.billing import Order
    from app.models.platform import User
    tickets = support_service.list_tickets(
        platform_db, status=status, assignee_user_id=assignee_user_id,
        limit=limit, offset=offset, level=None if level == "all" else level,
    )
    ids = [t.id for t in tickets]
    orders = {o.ticket_id: o for o in platform_db.query(Order).filter(Order.ticket_id.in_(ids))} if ids else {}
    emails = dict(platform_db.query(User.id, User.email).filter(User.id.in_({t.requester_user_id for t in tickets}))) if ids else {}
    return [
        {
            "id": t.id, "public_id": t.public_id, "subject": t.subject,
            "status": t.status, "priority": t.priority, "category": t.category,
            "org_id": t.org_id, "assignee_user_id": t.assignee_user_id,
            "level": t.level, "from_end_user": t.app_id is not None, "escalated": t.escalated_at is not None,
            "requester_email": emails.get(t.requester_user_id),
            "order_id": orders[t.id].id if t.id in orders else None,
            "order_status": orders[t.id].status if t.id in orders else None,
            "created_at": t.created_at.isoformat() if t.created_at else None,
        }
        for t in tickets
    ]


@router.get("/tickets/{ticket_id}")
def get_ticket(
    ticket_id: int,
    ctx=Depends(require_platform_role("platform_support")),
    platform_db: Session = Depends(get_platform_db),
):
    """One ticket with every message (internal notes included), attachments and, for payments, the whole order."""
    ticket = support_service.get_ticket(platform_db, ticket_id)
    from app.models.billing import Order
    from app.models.support import SupportTicketAttachment
    from app.services import order_service
    order = platform_db.query(Order).filter(Order.ticket_id == ticket.id).first()
    attachments = platform_db.query(SupportTicketAttachment).filter(SupportTicketAttachment.ticket_id == ticket.id).all()
    return {
        **support_service.ticket_out(platform_db, ticket, "platform"),
        "requester_user_id": ticket.requester_user_id,
        "assignee_user_id": ticket.assignee_user_id,
        "order": order_service.order_out(platform_db, order, admin=True) if order else None,
        "attachments": [{"id": a.id, "filename": a.filename, "content_type": a.content_type, "size_bytes": a.size_bytes}
                        for a in attachments],
    }


@router.post("/tickets/{ticket_id}/reply")
def reply_to_ticket(
    ticket_id: int,
    payload: ReplyRequest,
    ctx=Depends(require_platform_role("platform_support")),
    platform_db: Session = Depends(get_platform_db),
):
    """Reply to the customer (emailed to them) or add an internal note (staff only)."""
    ticket = support_service.get_ticket(platform_db, ticket_id)
    msg = support_service.reply(platform_db, ticket, "agent", ctx.user, payload.body, payload.is_internal_note)
    return {"id": msg.id, "created_at": msg.created_at.isoformat() if msg.created_at else None}


@router.post("/tickets/{ticket_id}/assign")
def assign_ticket(
    ticket_id: int,
    payload: AssignRequest,
    ctx=Depends(require_platform_role("platform_support")),
    platform_db: Session = Depends(get_platform_db),
):
    """Assign a ticket to an agent."""
    ticket = support_service.assign_ticket(platform_db, ticket_id, payload.assignee_user_id, ctx.user.id)
    return {"assignee_user_id": ticket.assignee_user_id}


@router.post("/tickets/{ticket_id}/status")
def update_ticket_status(
    ticket_id: int,
    payload: StatusRequest,
    ctx=Depends(require_platform_role("platform_support")),
    platform_db: Session = Depends(get_platform_db),
):
    """Change a ticket's status."""
    ticket = support_service.update_ticket_status(platform_db, ticket_id, payload.status, ctx.user.id)
    return {"status": ticket.status}


@router.get("/tickets/{ticket_id}/attachments/{attachment_id}")
def attachment_link(
    ticket_id: int,
    attachment_id: int,
    ctx=Depends(require_platform_role("platform_support")),
    platform_db: Session = Depends(get_platform_db),
):
    """A five-minute link to the file on the storage host (never served from our domains)."""
    from app.core.errors import VhealthError
    from app.models.support import SupportTicketAttachment
    from app.services import object_storage
    att = platform_db.query(SupportTicketAttachment).filter(
        SupportTicketAttachment.id == attachment_id, SupportTicketAttachment.ticket_id == ticket_id).first()
    if att is None:
        raise VhealthError(404, "not_found", "Attachment not found")
    if not object_storage.enabled():
        raise VhealthError(503, "storage_not_configured", "File storage isn't configured on the server")
    return {"url": object_storage.signed_url(att.storage_key, att.content_type or "application/octet-stream"),
            "filename": att.filename}
