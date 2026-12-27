"""Authorization-code flow: hosted sign-in, consent, code exchange, scoped API access,
revocation from the account page, and the token-type rules around it."""
from __future__ import annotations

import base64
import hashlib
import re
from urllib.parse import parse_qs, urlencode, urlsplit

import pytest

from app.core.config import get_settings

PASSWORD = "StrongPass123!"
REDIRECT = "https://client.example/cb"
VERIFIER = "x" * 64
CHALLENGE = base64.urlsafe_b64encode(hashlib.sha256(VERIFIER.encode()).digest()).rstrip(b"=").decode()


@pytest.fixture
def oauth_env(client, monkeypatch):
    # Plain-http test client: use the non-__Host- cookie name with Secure off.
    monkeypatch.setenv("SESSION_COOKIE_SECURE", "false")
    get_settings.cache_clear()
    yield client
    get_settings.cache_clear()


def _dev_app(client, scopes, is_public=False, email="dev-oauth@example.com"):
    client.post("/api/v1/account/signup", json={"email": email, "password": PASSWORD, "full_name": "Dev"})
    tok = client.post("/api/v1/account/login", json={"email": email, "password": PASSWORD}).json()["access_token"]
    h = {"Authorization": f"Bearer {tok}"}
    org_id = client.post("/api/v1/developer/organizations", json={"name": "Acme Health"}, headers=h).json()["id"]
    app = client.post(f"/api/v1/developer/organizations/{org_id}/apps", headers=h, json={
        "name": "Acme Coach", "redirect_uris": [REDIRECT], "scopes": scopes, "is_public": is_public,
    })
    assert app.status_code == 200, app.text
    return app.json(), org_id, h


def _authorize_url(client_id, scope="profile:read nutrition:write offline_access", state="st-1", challenge=CHALLENGE):
    params = {"client_id": client_id, "redirect_uri": REDIRECT, "response_type": "code", "scope": scope, "state": state}
    if challenge:
        params |= {"code_challenge": challenge, "code_challenge_method": "S256"}
    return "/api/v1/oauth/authorize?" + urlencode(params)


def _hosted_login(client, email, next_url):
    client.post("/account/signup", data={"email": email, "full_name": "End User", "password": PASSWORD})
    resp = client.post("/account/login", data={"email": email, "password": PASSWORD, "next": next_url},
                       follow_redirects=False)
    assert resp.status_code == 303, resp.text
    return resp.headers["location"]


def _consent(client, url, decision="allow"):
    page = client.get(url, follow_redirects=False)
    assert page.status_code == 200, page.text[:300]
    fields = dict(re.findall(r'name="(\w+)" value="([^"]*)"', page.text))
    fields["decision"] = decision
    return page, client.post("/api/v1/oauth/authorize", data=fields, follow_redirects=False)


def _code_from(resp):
    assert resp.status_code == 303, resp.text[:300]
    loc = urlsplit(resp.headers["location"])
    assert f"{loc.scheme}://{loc.netloc}{loc.path}" == REDIRECT
    return parse_qs(loc.query)


def _exchange(client, app, code, verifier=VERIFIER, secret=True):
    data = {"grant_type": "authorization_code", "client_id": app["client_id"], "code": code,
            "redirect_uri": REDIRECT, "code_verifier": verifier}
    if secret:
        data["client_secret"] = app["client_secret"]
    return client.post("/api/v1/oauth/token", data=data)


def test_full_authorization_code_flow(oauth_env):
    client = oauth_env
    app, org_id, dev_h = _dev_app(client, ["profile:read", "nutrition:write", "offline_access"])
    url = _authorize_url(app["client_id"])

    # Signed out -> hosted sign-in with next -> back to authorize.
    first = client.get(url, follow_redirects=False)
    assert first.status_code == 303 and first.headers["location"].startswith("/account/login?next=")
    assert _hosted_login(client, "end-user@example.com", url) == url

    page, decided = _consent(client, url)
    assert "Allow Acme Coach?" in page.text and "Acme Health" in page.text
    assert "Log and edit meals" in page.text
    params = _code_from(decided)
    assert params["state"] == ["st-1"]

    tokens = _exchange(client, app, params["code"][0])
    assert tokens.status_code == 200, tokens.text
    body = tokens.json()
    assert body["refresh_token"] and set(body["scope"].split()) == {"profile:read", "nutrition:write", "offline_access"}
    h = {"Authorization": f"Bearer {body['access_token']}"}

    # Granted scopes work; anything else is refused.
    assert client.get("/api/v1/auth/me", headers=h).json()["email"] == "end-user@example.com"
    meal = client.post("/api/v1/meals", headers=h, json={"items": [{"cleaned_food_name": "Oats", "calories_kcal": 300}]})
    assert meal.status_code == 201, meal.text
    # The write is attributed to the app and its organization.
    from app.db.session import get_platform_session_factory
    from app.models.domain import MealLog
    with get_platform_session_factory()() as db:
        row = db.query(MealLog).filter(MealLog.id == meal.json()["meal"]["id"]).one()
        assert (row.source_app_id, row.source_org_id) == (app["id"], org_id)
    assert client.get("/api/v1/meals", headers=h).status_code == 200
    denied = client.get("/api/v1/exercises", headers=h)
    assert denied.status_code == 403 and denied.json()["error"]["code"] == "insufficient_scope"
    for method, path in [("post", "/api/v1/auth/tokens"), ("get", "/api/v1/developer/organizations"),
                         ("delete", "/api/v1/account"), ("get", "/api/v1/account/export")]:
        r = getattr(client, method)(path, headers=h, **({"json": {"name": "x"}} if method == "post" else {}))
        assert r.status_code == 403 and r.json()["error"]["code"] == "session_required", (path, r.text)
    info = client.get("/api/v1/oauth/userinfo", headers=h).json()
    assert info["email"] == "end-user@example.com"

    # The app's traffic is metered for its organization.
    usage = client.get(f"/api/v1/developer/organizations/{org_id}/usage", headers=dev_h).json()["meters"]
    assert usage["api_request"] >= 4 and usage["mau"] == 1

    # Same scopes again: no second consent screen.
    again = client.get(_authorize_url(app["client_id"], state="st-2"), follow_redirects=False)
    assert _code_from(again)["state"] == ["st-2"]

    # Refresh works (offline_access) and rotates.
    refreshed = client.post("/api/v1/oauth/token", data={"grant_type": "refresh_token", "client_id": app["client_id"],
                            "client_secret": app["client_secret"], "refresh_token": body["refresh_token"]})
    assert refreshed.status_code == 200, refreshed.text

    # The user removes access from the account page: tokens die immediately.
    account = client.get("/account")
    assert "Acme Coach" in account.text
    grant_id = re.search(r'/account/apps/(\d+)/revoke', account.text).group(1)
    csrf = re.search(r'name="csrf" value="([^"]+)"', account.text).group(1)
    assert client.post(f"/account/apps/{grant_id}/revoke", data={"csrf": csrf}, follow_redirects=False).status_code == 303
    assert client.get("/api/v1/auth/me", headers=h).status_code == 401
    assert client.post("/api/v1/oauth/token", data={"grant_type": "refresh_token", "client_id": app["client_id"],
                       "client_secret": app["client_secret"], "refresh_token": refreshed.json()["refresh_token"]}
                       ).status_code in (400, 401)
    assert "Acme Coach" not in client.get("/account").text


def test_deny_redirects_with_access_denied(oauth_env):
    client = oauth_env
    app, _, _ = _dev_app(client, ["profile:read"])
    url = _authorize_url(app["client_id"], scope="profile:read")
    _hosted_login(client, "denier@example.com", url)
    _, decided = _consent(client, url, decision="deny")
    params = _code_from(decided)
    assert params["error"] == ["access_denied"] and params["state"] == ["st-1"] and "code" not in params


def test_no_refresh_token_without_offline_access_and_pkce_enforced(oauth_env):
    client = oauth_env
    app, _, _ = _dev_app(client, ["profile:read"])
    url = _authorize_url(app["client_id"], scope="profile:read")
    _hosted_login(client, "pkce@example.com", url)
    code = _code_from(_consent(client, url)[1])["code"][0]
    assert _exchange(client, app, code, verifier="wrong" * 10).status_code == 400
    code = _code_from(client.get(_authorize_url(app["client_id"], scope="profile:read"), follow_redirects=False))["code"][0]
    body = _exchange(client, app, code).json()
    assert "refresh_token" not in body and body["access_token"]


def test_public_client_requires_pkce(oauth_env):
    client = oauth_env
    app, _, _ = _dev_app(client, ["profile:read"], is_public=True)
    params = _code_from(client.get(_authorize_url(app["client_id"], scope="profile:read", challenge=None),
                                   follow_redirects=False))
    assert params["error"] == ["invalid_request"]


def test_bad_requests(oauth_env):
    client = oauth_env
    app, _, _ = _dev_app(client, ["profile:read"])
    # Unregistered redirect URI: shown to the user, never redirected.
    bad = client.get(_authorize_url(app["client_id"]).replace("client.example", "evil.example"), follow_redirects=False)
    assert bad.status_code == 400 and "Redirect URI not registered" in bad.text
    # Scope the app did not register.
    params = _code_from(client.get(_authorize_url(app["client_id"], scope="nutrition:write"), follow_redirects=False))
    assert params["error"] == ["invalid_scope"]
    # Missing state.
    params = _code_from(client.get(_authorize_url(app["client_id"], scope="profile:read", state=""), follow_redirects=False))
    assert params["error"] == ["invalid_request"]
    # Consent POST without a valid CSRF token never issues a code.
    url = _authorize_url(app["client_id"], scope="profile:read")
    _hosted_login(client, "csrf@example.com", url)
    page = client.get(url)
    fields = dict(re.findall(r'name="(\w+)" value="([^"]*)"', page.text)) | {"csrf": "forged", "decision": "allow"}
    forged = client.post("/api/v1/oauth/authorize", data=fields, follow_redirects=False)
    assert forged.status_code == 403 and "location" not in forged.headers


def test_app_registration_validates_scopes_and_redirects(oauth_env):
    client = oauth_env
    _, org_id, h = _dev_app(client, ["profile:read"])
    for body in ({"name": "x", "scopes": ["meals:write"]}, {"name": "x", "redirect_uris": ["http://evil.example/cb"]}):
        assert client.post(f"/api/v1/developer/organizations/{org_id}/apps", headers=h, json=body).status_code == 422


def test_login_next_is_never_an_external_redirect(oauth_env):
    client = oauth_env
    assert _hosted_login(client, "next@example.com", "https://evil.example/") == "/account"
    assert _hosted_login(client, "next2@example.com", "//evil.example/x") == "/account"


def test_unverified_user_cannot_authorize(oauth_env, monkeypatch):
    client = oauth_env
    app, _, _ = _dev_app(client, ["profile:read"])
    monkeypatch.setenv("EMAIL_VERIFICATION_REQUIRED", "true")
    get_settings.cache_clear()
    url = _authorize_url(app["client_id"], scope="profile:read")
    _hosted_login(client, "unverified-oauth@example.com", url)
    page = client.get(url, follow_redirects=False)
    assert page.status_code == 200 and "Verify your email first" in page.text


def test_client_credentials_and_pat_limits(oauth_env):
    client = oauth_env
    app, _, dev_h = _dev_app(client, ["profile:read"])
    cc = client.post("/api/v1/oauth/token", data={"grant_type": "client_credentials", "client_id": app["client_id"],
                     "client_secret": app["client_secret"]}).json()["access_token"]
    r = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {cc}"})
    assert r.status_code == 403 and r.json()["error"]["code"] == "app_token_not_allowed"

    pat = client.post("/api/v1/auth/tokens", headers=dev_h, json={"name": "agent", "scopes": ["mcp"]}).json()["token"]
    ph = {"Authorization": f"Bearer {pat}"}
    escalate = client.post("/api/v1/auth/tokens", headers=ph, json={"name": "wider", "scopes": ["*"]})
    assert escalate.status_code == 403 and escalate.json()["error"]["code"] == "session_required"
    assert client.request("DELETE", "/api/v1/account", headers=ph, json={"password": PASSWORD}).status_code == 403


def test_account_page_tokens(oauth_env):
    client = oauth_env
    assert client.get("/account", follow_redirects=False).headers["location"] == "/account/login?next=%2Faccount"
    _hosted_login(client, "tokens@example.com", "/account")
    page = client.get("/account")
    csrf = re.search(r'name="csrf" value="([^"]+)"', page.text).group(1)
    created = client.post("/account/tokens", data={"csrf": csrf, "name": "Claude", "scopes": ["mcp"], "expires_in_days": "30"})
    token = re.search(r'id="new-token">(vhl_[^<]+)<', created.text).group(1)
    init = client.post("/mcp", headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
                       json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
    assert init.status_code == 200
    token_id = re.search(r'/account/tokens/(\d+)/revoke', created.text).group(1)
    client.post(f"/account/tokens/{token_id}/revoke", data={"csrf": csrf})
    assert client.post("/mcp", headers={"Authorization": f"Bearer {token}"},
                       json={"jsonrpc": "2.0", "id": 2, "method": "tools/list"}).status_code == 401
    # A forged form is refused with a page, not a raw error.
    forged = client.post("/account/tokens", data={"csrf": "nope", "name": "x", "scopes": ["mcp"]})
    assert "Please try again" in forged.text
