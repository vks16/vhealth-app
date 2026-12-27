from __future__ import annotations

import asyncio
from datetime import timedelta


def test_job_locking(client, db_session):
    """Acquire, re-acquire (blocked), release, re-acquire (success)."""
    from app.worker import _acquire_lock, _release_lock, WORKER_ID
    assert _acquire_lock(db_session, "test_lock") is True
    assert _acquire_lock(db_session, "test_lock") is False
    _release_lock(db_session, "test_lock")
    assert _acquire_lock(db_session, "test_lock") is True


def test_job_locking_expired(client, db_session):
    """Expired lock can be re-acquired."""
    from app.worker import _acquire_lock
    from app.models.system import JobLock
    from app.core.security import utcnow
    db_session.add(JobLock(
        job_name="expired_lock",
        worker_id="old-worker",
        locked_until=utcnow() - timedelta(seconds=10),
    ))
    db_session.commit()
    assert _acquire_lock(db_session, "expired_lock") is True


def test_job_cleanup_tokens(client, db_session):
    """Expired tokens older than 7 days are cleaned up."""
    from app.worker import job_cleanup_tokens
    from app.models.identity import EmailVerificationToken
    from app.core.security import utcnow
    client.post("/api/v1/account/signup", json={
        "email": "tokenuser@test.com", "password": "StrongPass123!", "full_name": "Token User",
    })
    from app.models.platform import User
    user = db_session.query(User).first()
    old = utcnow() - timedelta(days=10)
    db_session.add(EmailVerificationToken(
        user_id=user.id,
        token_hash="expired_hash_123",
        expires_at=old,
    ))
    db_session.commit()
    count = job_cleanup_tokens(db_session)
    assert count >= 1
    remaining = db_session.query(EmailVerificationToken).filter(
        EmailVerificationToken.token_hash == "expired_hash_123"
    ).first()
    assert remaining is None


def test_job_expire_trials(client, db_session):
    """Expired trialing subscriptions transition to active."""
    from app.worker import job_expire_trials
    from app.models.billing import Subscription, BillingAccount
    from app.models.pricing import Plan, PlanVersion, PlanPrice
    from app.core.security import utcnow

    plan = Plan(code="trial_test", name="Trial Test", audience="developer")
    db_session.add(plan)
    db_session.flush()
    pv = PlanVersion(plan_id=plan.id, version=1, limits_json={}, features_json={}, trial_days=14)
    db_session.add(pv)
    db_session.flush()
    pp = PlanPrice(plan_version_id=pv.id, provider="manual", currency="usd", interval="month", unit_amount=0)
    db_session.add(pp)
    db_session.flush()
    ba = BillingAccount(owner_type="user", owner_id=1, provider="manual", currency="usd")
    db_session.add(ba)
    db_session.flush()
    sub = Subscription(
        owner_type="user", owner_id=1,
        plan_version_id=pv.id, plan_price_id=pp.id,
        billing_account_id=ba.id,
        provider="manual", status="trialing",
        trial_ends_at=utcnow() - timedelta(hours=1),
    )
    db_session.add(sub)
    db_session.commit()

    count = job_expire_trials(db_session)
    assert count == 1
    db_session.refresh(sub)
    assert sub.status == "active"
    assert sub.current_period_start is not None


def test_job_send_emails(client, db_session):
    """Queued emails get processed (marked sent/failed based on SMTP config)."""
    from app.worker import job_send_emails
    from app.services.email_service import queue_email

    row = queue_email(db_session, "test@example.com", "Test Subject", "Test body", template="test")
    assert row.status == "queued"

    count = asyncio.run(job_send_emails(db_session))
    assert count == 1
    db_session.refresh(row)
    # SMTP not configured in tests, so it fails gracefully and says why.
    assert row.status == "failed"
    assert "SMTP is not configured" in row.error


def test_job_send_emails_records_smtp_error(client, db_session, monkeypatch, admin_token):
    """A rejected SMTP login is stored on the row and shown to platform admins."""
    import aiosmtplib
    from app.core.config import get_settings
    from app.services.email_service import queue_email
    from app.worker import job_send_emails

    monkeypatch.setenv("SMTP_HOST", "smtp.example.com")
    monkeypatch.setenv("SMTP_USER", "mailer@example.com")
    monkeypatch.setenv("SMTP_PASSWORD", "super-secret-app-password")
    get_settings.cache_clear()

    async def reject(*args, **kwargs):
        raise aiosmtplib.SMTPAuthenticationError(535, "5.7.8 Username and Password not accepted")

    monkeypatch.setattr(aiosmtplib, "send", reject)
    row = queue_email(db_session, "dev@example.com", "Verify", "Body", template="verify_email")
    asyncio.run(job_send_emails(db_session))
    db_session.refresh(row)
    assert row.status == "failed"
    assert "535" in row.error and "not accepted" in row.error
    assert "super-secret-app-password" not in row.error

    headers = {"Authorization": f"Bearer {admin_token}"}
    health = client.get("/api/v1/platform/system/health", headers=headers).json()
    assert health["failed_emails"] >= 1 and "535" in health["last_email_error"]
    emails = client.get("/api/v1/platform/system/emails", headers=headers).json()["items"]
    assert emails[0]["error"] == row.error
    get_settings.cache_clear()


def test_queue_email(client, db_session):
    """queue_email creates an EmailLog row with queued status."""
    from app.services.email_service import queue_email
    row = queue_email(db_session, "user@example.com", "Welcome", "Hello!", body_html="<p>Hello!</p>")
    assert row.id is not None
    assert row.status == "queued"
    assert row.body_text == "Hello!"
    assert row.body_html == "<p>Hello!</p>"
