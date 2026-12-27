"""Platform admin system API (/api/v1/platform/system): health, audit log, email log and webhook events."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.api.deps import get_platform_db, require_platform_role
from app.models.system import EmailLog, WebhookEvent, AuditLog
from app.models.billing import BillingEvent

router = APIRouter(prefix="/platform/system", tags=["platform-system"])


@router.get("/health")
def system_health(
    ctx=Depends(require_platform_role("platform_readonly")),
    platform_db: Session = Depends(get_platform_db),
):
    """Database status and counts of pending/failed emails and failed webhooks, with the last email error."""
    db_ok = False
    try:
        platform_db.execute(text("SELECT 1"))
        db_ok = True
    except Exception:
        pass

    pending_emails = platform_db.query(EmailLog).filter(EmailLog.status == "queued").count()
    # Failed sends usually mean SMTP_* is missing or wrong (verification and reset emails depend on it).
    failed_emails = platform_db.query(EmailLog).filter(EmailLog.status == "failed").count()
    failed_webhooks = platform_db.query(BillingEvent).filter(BillingEvent.status == "failed").count()
    last_failed = (
        platform_db.query(EmailLog).filter(EmailLog.status == "failed").order_by(EmailLog.id.desc()).first()
    )

    return {
        "database": "ok" if db_ok else "error",
        "pending_emails": pending_emails,
        "failed_emails": failed_emails,
        "last_email_error": last_failed.error if last_failed else None,
        "failed_webhooks": failed_webhooks,
    }


@router.get("/audit")
def list_audit_logs(
    action: str | None = None,
    org_id: int | None = None,
    actor_id: int | None = None,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    ctx=Depends(require_platform_role("platform_readonly")),
    platform_db: Session = Depends(get_platform_db),
):
    """Audit entries, newest first, filterable by action, organization or actor, with the acting person's email."""
    query = platform_db.query(AuditLog)
    if action:
        query = query.filter(AuditLog.action == action)
    if org_id:
        query = query.filter(AuditLog.org_id == org_id)
    if actor_id:
        query = query.filter(AuditLog.actor_id == actor_id)
    total = query.count()
    logs = query.order_by(AuditLog.created_at.desc(), AuditLog.id.desc()).offset(offset).limit(limit).all()
    from app.models.platform import User
    emails = dict(platform_db.query(User.id, User.email).filter(
        User.id.in_({l.actor_id for l in logs if l.actor_type == "user" and l.actor_id}))) if logs else {}
    return {
        "items": [
            {
                "id": l.id, "actor_type": l.actor_type, "actor_id": l.actor_id,
                "actor_email": emails.get(l.actor_id) if l.actor_type == "user" else None,
                "action": l.action, "target_type": l.target_type, "target_id": l.target_id,
                "org_id": l.org_id, "ip": l.ip,
                "created_at": l.created_at.isoformat() if l.created_at else None,
            }
            for l in logs
        ],
        "total": total,
    }


@router.get("/emails")
def list_email_logs(
    status: str | None = None,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    ctx=Depends(require_platform_role("platform_readonly")),
    platform_db: Session = Depends(get_platform_db),
):
    """Emails sent or queued, newest first."""
    query = platform_db.query(EmailLog)
    if status:
        query = query.filter(EmailLog.status == status)
    total = query.count()
    logs = query.order_by(EmailLog.created_at.desc()).offset(offset).limit(limit).all()
    return {
        "items": [
            {
                "id": l.id, "to_email": l.to_email, "template": l.template,
                "subject": l.subject, "status": l.status, "error": l.error,
                "created_at": l.created_at.isoformat() if l.created_at else None,
            }
            for l in logs
        ],
        "total": total,
    }


@router.get("/webhooks")
def list_webhook_events(
    provider: str | None = None,
    status: str | None = None,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    ctx=Depends(require_platform_role("platform_readonly")),
    platform_db: Session = Depends(get_platform_db),
):
    """Payment webhook deliveries, newest first."""
    query = platform_db.query(WebhookEvent)
    if provider:
        query = query.filter(WebhookEvent.provider == provider)
    if status:
        query = query.filter(WebhookEvent.status == status)
    total = query.count()
    events = query.order_by(WebhookEvent.created_at.desc()).offset(offset).limit(limit).all()
    return {
        "items": [
            {
                "id": e.id, "provider": e.provider, "event_id": e.event_id,
                "event_type": e.event_type, "status": e.status,
                "processed_at": e.processed_at.isoformat() if e.processed_at else None,
                "created_at": e.created_at.isoformat() if e.created_at else None,
            }
            for e in events
        ],
        "total": total,
    }
