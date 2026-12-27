"""Every way of signing in asks for the MFA code when it's on, and shares one limit on guesses."""
from __future__ import annotations

import pyotp
import pytest

from app.api import pages
from app.core.config import get_settings
from app.db.session import get_platform_session_factory
from app.models.identity import MfaCredential, UserSession
from app.models.platform import RefreshToken, User
from app.services import identity_service
from tests.conftest import register_user

EMAIL = "two-step@example.com"
PASSWORD = "StrongPass123!"
WRONG_CODE = "not-a-code"
API_LOGINS = ["/api/v1/auth/login", "/api/v1/account/login"]


@pytest.fixture
def browser(client):
    client.base_url = "https://testserver"  # the sign-in cookies are Secure
    return client


@pytest.fixture
def limit_of_three(client, monkeypatch):
    monkeypatch.setenv("RL_LOGIN_LIMIT", "3")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def _turn_on_mfa(client, email=EMAIL) -> pyotp.TOTP:
    register_user(client, email, PASSWORD)
    with get_platform_session_factory()() as db:
        user = db.query(User).filter(User.email == email).one()
        totp = pyotp.TOTP(identity_service.enroll_mfa(db, user)[0])
        identity_service.confirm_mfa(db, user, totp.now())
    return totp


def _sessions(email=EMAIL) -> int:
    with get_platform_session_factory()() as db:
        user_id = db.query(User).filter(User.email == email).one().id
        return sum(db.query(m).filter(m.user_id == user_id).count() for m in (RefreshToken, UserSession))


def _form(client, email=EMAIL, password=PASSWORD, ip="198.51.100.1", **extra):
    return client.post("/account/login", data={"email": email, "password": password, **extra},
                       headers={"X-Forwarded-For": ip}, follow_redirects=False)


@pytest.mark.parametrize("path", API_LOGINS)
def test_api_sign_in_needs_the_code_when_mfa_is_on(client, path):
    totp = _turn_on_mfa(client)
    before = _sessions()
    body = {"email": EMAIL, "password": PASSWORD}

    for extra, code in (({}, "mfa_required"), ({"mfa_code": ""}, "mfa_required"), ({"mfa_code": WRONG_CODE}, "invalid_mfa")):
        refused = client.post(path, json=body | extra)
        assert refused.status_code == 401
        assert refused.json()["error"]["code"] == code
    # A wrong password never reveals that the account has MFA on.
    assert client.post(path, json=body | {"password": "nope"}).json()["error"]["code"] == "invalid_credentials"
    assert _sessions() == before

    signed_in = client.post(path, json=body | {"mfa_code": totp.now()})
    assert signed_in.status_code == 200, signed_in.text
    # A session that already passed the check keeps refreshing without a new code.
    assert client.post("/api/v1/auth/refresh", json={"refresh_token": signed_in.json()["refresh_token"]}).status_code == 200


@pytest.mark.parametrize("path", API_LOGINS)
def test_api_sign_in_without_mfa_is_unchanged(client, path):
    register_user(client, EMAIL, PASSWORD)
    assert client.post(path, json={"email": EMAIL, "password": PASSWORD}).status_code == 200


def test_started_but_unconfirmed_mfa_does_not_ask_for_a_code(client):
    register_user(client, EMAIL, PASSWORD)
    with get_platform_session_factory()() as db:
        identity_service.enroll_mfa(db, db.query(User).filter(User.email == EMAIL).one())
    assert client.post(API_LOGINS[0], json={"email": EMAIL, "password": PASSWORD}).status_code == 200


def test_hosted_form_needs_the_code_when_mfa_is_on(client):
    totp = _turn_on_mfa(client)
    assert "MFA code required" in _form(client).text
    assert "Invalid MFA code" in _form(client, mfa_code=WRONG_CODE).text
    assert _form(client, mfa_code=totp.now()).status_code == 303


class _Google:
    """Stands in for Google: whoever comes back owns ``email``."""

    def __init__(self, email):
        self.email = email

    async def authorize_access_token(self, _request):
        return {"userinfo": {"email": self.email, "name": "G", "sub": f"g-{self.email}"}}


def _verify_email(email=EMAIL):
    with get_platform_session_factory()() as db:
        db.query(User).filter(User.email == email).update({"email_verified_at": identity_service.utcnow()})
        db.commit()


def test_google_sign_in_asks_for_the_code_when_mfa_is_on(browser, monkeypatch):
    totp = _turn_on_mfa(browser)
    _verify_email()
    monkeypatch.setattr(pages.oauth, "google", _Google(EMAIL), raising=False)
    before = _sessions()

    back = browser.get("/account/google/callback", follow_redirects=False)
    assert back.headers["location"] == "/account/two-step"
    assert "vh_session" not in back.headers.get("set-cookie", "")
    assert "authenticator" in browser.get("/account/two-step").text
    assert browser.get("/account", follow_redirects=False).status_code == 303  # not signed in yet

    for code, message in (("", "MFA code required"), (WRONG_CODE, "Invalid MFA code")):
        refused = browser.post("/account/two-step", data={"mfa_code": code}, follow_redirects=False)
        assert message in refused.text and "vh_session" not in refused.headers.get("set-cookie", "")
    assert _sessions() == before

    done = browser.post("/account/two-step", data={"mfa_code": totp.now()}, follow_redirects=False)
    assert done.status_code == 303 and done.headers["location"] == "/account"
    assert browser.get("/account").status_code == 200 and _sessions() == before + 1
    # The step is used up.
    assert browser.get("/account/two-step", follow_redirects=False).headers["location"] == "/account/login"


def test_google_sign_in_without_mfa_is_unchanged(browser, monkeypatch):
    register_user(browser, EMAIL, PASSWORD)
    _verify_email()
    monkeypatch.setattr(pages.oauth, "google", _Google(EMAIL), raising=False)
    back = browser.get("/account/google/callback", follow_redirects=False)
    assert back.headers["location"] == "/account" and "vh_session" in back.headers["set-cookie"]


def test_google_owner_is_not_locked_out_by_mfa_set_up_before_they_verified(browser, monkeypatch):
    _turn_on_mfa(browser)  # someone registered this address without owning it
    monkeypatch.setattr(pages.oauth, "google", _Google(EMAIL), raising=False)
    assert browser.get("/account/google/callback", follow_redirects=False).headers["location"] == "/account"
    with get_platform_session_factory()() as db:
        assert db.query(MfaCredential).count() == 0


def test_two_step_page_needs_a_google_sign_in_first(client):
    for resp in (client.get("/account/two-step", follow_redirects=False),
                 client.post("/account/two-step", data={"mfa_code": "123456"}, follow_redirects=False)):
        assert resp.status_code == 303 and resp.headers["location"] == "/account/login"


def test_two_step_code_guesses_are_limited(browser, monkeypatch, limit_of_three):
    totp = _turn_on_mfa(browser)
    _verify_email()
    monkeypatch.setattr(pages.oauth, "google", _Google(EMAIL), raising=False)
    browser.get("/account/google/callback", follow_redirects=False)
    for n in range(3):
        assert browser.post("/account/two-step", data={"mfa_code": WRONG_CODE},
                            headers={"X-Forwarded-For": f"198.51.100.{n}"}).status_code == 200
    blocked = browser.post("/account/two-step", data={"mfa_code": totp.now()}, follow_redirects=False)
    assert blocked.status_code == 429


def test_hosted_form_limits_guesses_per_account(client, limit_of_three):
    register_user(client, EMAIL, PASSWORD)
    register_user(client, "someone-else@example.com", PASSWORD)
    for n in range(3):  # a new address each time doesn't help
        assert "Invalid credentials" in _form(client, password="wrong", ip=f"198.51.100.{n}").text
    blocked = _form(client, email=f" {EMAIL.upper()} ", ip="198.51.100.9")
    assert blocked.status_code == 429 and "Retry-After" in blocked.headers
    assert "<form" in blocked.text and "Rate limit exceeded" in blocked.text
    # Nor does another way of signing in; other accounts aren't affected.
    for path in API_LOGINS:
        assert client.post(path, json={"email": EMAIL, "password": PASSWORD}).status_code == 429
    assert _form(client, email="someone-else@example.com", ip="198.51.100.9").status_code == 303


def test_hosted_form_limits_guesses_per_address(client, limit_of_three):
    register_user(client, EMAIL, PASSWORD)
    for n in range(3):
        _form(client, email=f"guess{n}@example.com", password="wrong")
    assert _form(client).status_code == 429
    assert _form(client, ip="198.51.100.2").status_code == 303


def test_hosted_form_checks_the_captcha_when_enabled(client, monkeypatch):
    assert "cf-turnstile" not in client.get("/account/login").text
    register_user(client, EMAIL, PASSWORD)
    monkeypatch.setenv("CAPTCHA_ENABLED", "true")
    monkeypatch.setenv("TURNSTILE_SITE_KEY", "site-key")
    get_settings.cache_clear()
    try:
        assert 'data-sitekey="site-key"' in client.get("/account/login").text
        refused = _form(client)
        assert refused.status_code == 200 and "CAPTCHA verification token is required" in refused.text

        seen = []

        async def accept(token, _ip):
            seen.append(token)

        monkeypatch.setattr(pages, "verify_turnstile", accept)
        assert _form(client, **{"cf-turnstile-response": "solved"}).status_code == 303
        assert seen == ["solved"]
    finally:
        get_settings.cache_clear()
