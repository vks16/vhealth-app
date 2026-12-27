"""Transactional account emails, queued in email_log for the worker to send.

Links point at the hosted account pages on the API host (``account_base_url``)
or, for organization invites, at the developer console (``console_base_url``).
"""
from __future__ import annotations

from html import escape
from urllib.parse import quote

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models.system import EmailLog
from app.services.email_service import queue_email


def _html(paragraphs: list[str], link: str, button: str) -> str:
    """A simple HTML email body: paragraphs and one button linking to ``link``."""
    body = "".join(f"<p>{escape(p)}</p>" for p in paragraphs)
    return (
        "<div style=\"font-family:system-ui,sans-serif;max-width:520px\">"
        f"{body}"
        f"<p><a href=\"{escape(link)}\" style=\"display:inline-block;padding:10px 16px;"
        "background:#2563eb;color:#fff;border-radius:6px;text-decoration:none\">"
        f"{escape(button)}</a></p>"
        f"<p style=\"color:#64748b;font-size:12px\">Or open this link: {escape(link)}</p>"
        "</div>"
    )


def verification_link(raw_token: str) -> str:
    """The account page link that verifies an email with this token."""
    base = get_settings().account_base_url.rstrip("/")
    return f"{base}/account/verify-email?token={quote(raw_token)}"


def reset_link(raw_token: str) -> str:
    """The account page link that resets a password with this token."""
    base = get_settings().account_base_url.rstrip("/")
    return f"{base}/account/reset-password?token={quote(raw_token)}"


def invite_link(raw_token: str) -> str:
    """The console link that accepts an organization invite with this token."""
    base = get_settings().console_base_url.rstrip("/")
    return f"{base}/invite?token={quote(raw_token)}"


def queue_verification_email(platform_db: Session, to: str, name: str, raw_token: str) -> EmailLog:
    """Queue the "verify your email" message."""
    link = verification_link(raw_token)
    lines = [
        f"Hi {name or 'there'},",
        "Confirm your email address to finish setting up your Vhealth account. The link expires in 24 hours.",
    ]
    return queue_email(
        platform_db,
        to=to,
        subject="Verify your Vhealth email",
        body_text="\n\n".join(lines + [link, "If you did not create an account, ignore this email."]),
        body_html=_html(lines + ["If you did not create an account, ignore this email."], link, "Verify email"),
        template="verify_email",
    )


def queue_password_reset_email(platform_db: Session, to: str, name: str, raw_token: str) -> EmailLog:
    """Queue the "reset your password" message."""
    link = reset_link(raw_token)
    lines = [
        f"Hi {name or 'there'},",
        "Someone asked to reset the password for your Vhealth account. The link expires in 1 hour.",
    ]
    tail = "If it was not you, ignore this email; your password stays the same."
    return queue_email(
        platform_db,
        to=to,
        subject="Reset your Vhealth password",
        body_text="\n\n".join(lines + [link, tail]),
        body_html=_html(lines + [tail], link, "Reset password"),
        template="password_reset",
    )


def queue_invite_email(
    platform_db: Session, to: str, org_name: str, inviter_name: str, role: str, raw_token: str
) -> EmailLog:
    """Queue the "you're invited to an organization" message."""
    link = invite_link(raw_token)
    lines = [
        f"{inviter_name or 'A teammate'} invited you to join {org_name} on Vhealth as {role}.",
        f"Sign in or create an account with {to}, then accept the invite.",
    ]
    return queue_email(
        platform_db,
        to=to,
        subject=f"You're invited to {org_name} on Vhealth",
        body_text="\n\n".join(lines + [link]),
        body_html=_html(lines, link, "Accept invite"),
        template="org_invite",
    )
