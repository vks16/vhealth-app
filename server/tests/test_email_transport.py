"""SMTP connection mode: implicit TLS on 465 (or SMTP_USE_SSL), STARTTLS on 587."""
from __future__ import annotations

import asyncio

import aiosmtplib
import pytest

from app.core.config import get_settings
from app.services.email_service import deliver_email


@pytest.mark.parametrize("port,use_ssl,expect_tls,expect_starttls", [
    ("587", "false", False, True),
    ("465", "false", True, False),   # used to connect in plain text -> "Unexpected EOF received"
    ("2525", "true", True, False),
])
def test_tls_mode_follows_port(monkeypatch, port, use_ssl, expect_tls, expect_starttls):
    for key, value in {"SMTP_HOST": "smtp.example.com", "SMTP_USER": "mailer@example.com",
                       "SMTP_PASSWORD": "pw", "SMTP_PORT": port, "SMTP_USE_SSL": use_ssl}.items():
        monkeypatch.setenv(key, value)
    get_settings.cache_clear()
    seen = {}

    async def fake_send(message, **kwargs):
        seen.update(kwargs)

    monkeypatch.setattr(aiosmtplib, "send", fake_send)
    assert asyncio.run(deliver_email("to@example.com", "Hi", "Body")) is None
    assert seen["use_tls"] is expect_tls and seen["start_tls"] is expect_starttls and seen["port"] == int(port)
    get_settings.cache_clear()
