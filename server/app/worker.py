"""Background worker: runs periodic jobs (send queued emails, end trials, expire unpaid orders, renewals, end unpaid periods,
clean tokens, issue queued invoices).

Started as its own container (``python -m app.worker``). Each job takes a database lock first, so
several workers never run the same job at once. Jobs are listed in ``JOBS``.
"""
from __future__ import annotations

import asyncio
import logging
import uuid
from datetime import timedelta

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.security import ensure_utc, utcnow
from app.db.session import get_platform_session_factory

logger = logging.getLogger(__name__)

WORKER_ID = uuid.uuid4().hex[:12]


def _acquire_lock(db: Session, job_name: str, ttl_seconds: int = 120) -> bool:
    """Try to acquire a job lock. Returns True if acquired."""
    from app.models.system import JobLock
    now = utcnow()
    existing = db.query(JobLock).filter(JobLock.job_name == job_name).first()
    if existing:
        if ensure_utc(existing.locked_until) > now:
            return False
        existing.worker_id = WORKER_ID
        existing.locked_until = now + timedelta(seconds=ttl_seconds)
    else:
        db.add(JobLock(
            job_name=job_name,
            worker_id=WORKER_ID,
            locked_until=now + timedelta(seconds=ttl_seconds),
        ))
    db.commit()
    return True


def _release_lock(db: Session, job_name: str) -> None:
    """Release this worker's lock on a job so the next run (here or elsewhere) can take it."""
    from app.models.system import JobLock
    db.query(JobLock).filter(
        JobLock.job_name == job_name, JobLock.worker_id == WORKER_ID
    ).delete()
    db.commit()


async def job_send_emails(db: Session) -> int:
    """Send queued emails. Returns count sent."""
    from app.models.system import EmailLog
    from app.services.email_service import deliver_email

    rows = db.query(EmailLog).filter(EmailLog.status == "queued").limit(50).all()
    sent = 0
    for row in rows:
        error = await deliver_email(
            to=row.to_email,
            subject=row.subject,
            body_text=row.body_text or "",
            body_html=row.body_html,
            template=row.template,
        )
        row.status = "failed" if error else "sent"
        row.error = error
        sent += 1
    if rows:
        db.commit()
    return sent


def job_expire_trials(db: Session) -> int:
    """End trials whose time is up. A trial of a paid plan is canceled (back to Free): nobody has
    paid, and paying is an order the customer starts. A trial of a free plan simply continues.

    Returns:
        How many trials ended.
    """
    from app.models.billing import Subscription
    now = utcnow()
    expired = db.query(Subscription).filter(
        Subscription.status == "trialing",
        Subscription.trial_ends_at.isnot(None),
        Subscription.trial_ends_at < now,
    ).all()
    count = 0
    for sub in expired:
        count += 1
        if sub.unit_amount > 0:
            sub.status = "canceled"
            sub.ended_at = now
            continue
        sub.status = "active"
        sub.current_period_start = now
        if sub.interval == "year":
            sub.current_period_end = now + timedelta(days=365)
        else:
            sub.current_period_end = now + timedelta(days=30)
    if expired:
        db.commit()
    return count


def job_cleanup_tokens(db: Session) -> int:
    """Delete expired and consumed tokens older than 7 days."""
    from app.models.identity import EmailVerificationToken, PasswordResetToken
    from app.models.oauth import OAuthAuthorizationCode
    cutoff = utcnow() - timedelta(days=7)
    total = 0
    for model in (EmailVerificationToken, PasswordResetToken, OAuthAuthorizationCode):
        count = db.query(model).filter(model.expires_at < cutoff).delete()
        total += count
    db.commit()
    return total


def job_expire_orders(db: Session) -> int:
    """Unpaid orders older than three days stop holding their coupon use."""
    from app.services import order_service
    return order_service.expire_pending(db)


def job_renewals(db: Session) -> int:
    """Renewal orders 3 days before a paid period ends, emailed to billing members."""
    from app.services import renewal_service
    return renewal_service.create_renewals(db)


def job_end_periods(db: Session) -> int:
    """Unpaid subscriptions past their period end drop to Free."""
    from app.services import renewal_service
    return renewal_service.end_lapsed(db)


def job_issue_invoices(db: Session) -> int:
    """Issue queued GST invoices, oldest payment first; failures keep their reason for the admin."""
    from app.services import invoice_service
    return invoice_service.issue_pending(db, include_failed=False)["issued"]


JOBS = [
    ("send_emails", job_send_emails, True),
    ("expire_trials", job_expire_trials, False),
    ("expire_orders", job_expire_orders, False),
    ("renewals", job_renewals, False),
    ("end_periods", job_end_periods, False),
    ("cleanup_tokens", job_cleanup_tokens, False),
    ("issue_invoices", job_issue_invoices, False),
]


async def _run_jobs() -> None:
    """Run every job once, skipping any another worker currently holds the lock for."""
    factory = get_platform_session_factory()
    db = factory()
    try:
        for job_name, job_fn, is_async in JOBS:
            if not _acquire_lock(db, job_name):
                continue
            try:
                if is_async:
                    count = await job_fn(db)
                else:
                    count = job_fn(db)
                if count:
                    logger.info("Job %s processed %d items", job_name, count)
            except Exception:
                logger.exception("Job %s failed", job_name)
            finally:
                _release_lock(db, job_name)
    finally:
        db.close()


async def worker_loop() -> None:
    """Run all jobs every WORKER_POLL_SECONDS forever; a failing round is logged and retried next time."""
    settings = get_settings()
    poll = settings.worker_poll_seconds
    logger.info("Worker started (id=%s, poll=%ds)", WORKER_ID, poll)
    while True:
        try:
            await _run_jobs()
        except Exception as exc:
            logger.exception("Worker job error: %s", exc)
        await asyncio.sleep(poll)


def main() -> None:
    """Entry point for ``python -m app.worker``."""
    logging.basicConfig(level=logging.INFO)
    asyncio.run(worker_loop())


if __name__ == "__main__":
    main()
