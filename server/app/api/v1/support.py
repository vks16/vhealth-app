"""End users' support API (/api/v1/support): an app lets its signed-in user write to the organization
behind it, using that user's app token. Any app token may call it; it only
ever reaches the user's own tickets about that app."""
from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import AuthContext, get_any_auth_context, get_platform_db
from app.core.errors import VhealthError
from app.models.oauth import DeveloperApp
from app.services import support_service

router = APIRouter(prefix="/support", tags=["support"])


class NewTicketRequest(BaseModel):
    """An end user's question to the app's organization."""
    subject: str = Field(min_length=1, max_length=300)
    body: str = Field(min_length=1, max_length=20000)


class MessageRequest(BaseModel):
    """An end user's reply."""
    body: str = Field(min_length=1, max_length=20000)


def app_user(ctx: AuthContext = Depends(get_any_auth_context)) -> AuthContext:
    """The caller, who must use an app token (the app names the organization the ticket goes to)."""
    if ctx.auth_kind != "oauth" or ctx.app_id is None:
        raise VhealthError(403, "app_token_required",
                           "Use an app's token; people write to an app's support from the app or their account page")
    return ctx


@router.get("/tickets")
def list_my_tickets(ctx: AuthContext = Depends(app_user), platform_db: Session = Depends(get_platform_db)):
    """The user's tickets about this app, newest first."""
    return support_service.requester_tickets(platform_db, ctx.user.id, ctx.app_id)


@router.post("/tickets", status_code=201)
def open_ticket(payload: NewTicketRequest, ctx: AuthContext = Depends(app_user),
                platform_db: Session = Depends(get_platform_db)):
    """Write to the organization behind this app. Their owners and admins are emailed."""
    app = platform_db.get(DeveloperApp, ctx.app_id)
    ticket = support_service.open_app_ticket(platform_db, ctx.user, app, payload.subject, payload.body, "api")
    return support_service.ticket_out(platform_db, ticket, "requester")


@router.get("/tickets/{public_id}")
def get_my_ticket(public_id: str, ctx: AuthContext = Depends(app_user), platform_db: Session = Depends(get_platform_db)):
    """One of the user's tickets about this app, without internal notes."""
    ticket = support_service.requester_ticket(platform_db, ctx.user.id, public_id, ctx.app_id)
    return support_service.ticket_out(platform_db, ticket, "requester")


@router.post("/tickets/{public_id}/messages")
def add_my_message(public_id: str, payload: MessageRequest, ctx: AuthContext = Depends(app_user),
                   platform_db: Session = Depends(get_platform_db)):
    """Reply on the user's ticket (reopens it if it was resolved or closed)."""
    ticket = support_service.requester_ticket(platform_db, ctx.user.id, public_id, ctx.app_id)
    support_service.reply(platform_db, ticket, "customer", ctx.user, payload.body)
    platform_db.refresh(ticket)
    return support_service.ticket_out(platform_db, ticket, "requester")
