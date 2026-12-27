"""Sending email over SMTP, and the queue the worker sends from (email_log)."""
from __future__ import annotations

import logging

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models.system import EmailLog

logger = logging.getLogger(__name__)


async def send_email(
    to: str,
    subject: str,
    body_text: str,
    body_html: str | None = None,
    template: str = "generic",
) -> bool:
    """Send an email via SMTP. Returns True on success."""
    return await deliver_email(to, subject, body_text, body_html, template) is None


async def deliver_email(
    to: str,
    subject: str,
    body_text: str,
    body_html: str | None = None,
    template: str = "generic",
) -> str | None:
    """Send an email via SMTP. Returns None when sent, else why it failed (no secrets)."""
    settings = get_settings()
    if not settings.smtp_host or not settings.smtp_user:
        logger.warning("SMTP not configured; skipping email to %s", to)
        return "SMTP is not configured: SMTP_HOST or SMTP_USER is empty in this container's environment"

    try:
        import aiosmtplib
        from email.message import EmailMessage

        msg = EmailMessage()
        msg["From"] = settings.smtp_from or settings.smtp_user
        msg["To"] = to
        msg["Subject"] = subject
        msg.set_content(body_text)
        if body_html:
            msg.add_alternative(body_html, subtype="html")

        # Port 465 speaks TLS from the first byte; a plain connection there is dropped
        # ("Unexpected EOF received"). Port 587 starts plain and upgrades with STARTTLS.
        implicit_tls = settings.smtp_use_ssl or settings.smtp_port == 465
        await aiosmtplib.send(
            msg,
            hostname=settings.smtp_host,
            port=settings.smtp_port,
            username=settings.smtp_user,
            password=settings.smtp_password,
            use_tls=implicit_tls,
            start_tls=settings.smtp_use_tls and not implicit_tls,
            timeout=30,
        )
        return None
    except Exception as exc:
        logger.error("Failed to send email to %s: %s", to, exc)
        # SMTP errors carry the server's reply (e.g. 535 bad credentials), never our password.
        return f"{type(exc).__name__}: {exc}"[:1000]


def queue_email(
    platform_db: Session,
    to: str,
    subject: str,
    body_text: str,
    body_html: str | None = None,
    template: str = "generic",
) -> EmailLog:
    """Queue an email for the worker to send."""
    row = EmailLog(
        to_email=to,
        template=template,
        subject=subject,
        body_text=body_text,
        body_html=body_html,
        status="queued",
    )
    platform_db.add(row)
    platform_db.commit()
    platform_db.refresh(row)
    return row


def log_email(
    platform_db: Session, to: str, template: str, subject: str, status: str, error: str | None = None
) -> None:
    """Log an already-sent email attempt."""
    row = EmailLog(
        to_email=to,
        template=template,
        subject=subject,
        status=status,
        error=error,
    )
    platform_db.add(row)
    platform_db.commit()
