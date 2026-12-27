"""White-labelled sign-in, sign-up and consent pages: an organization's name, logo and colour, only
when its plan has the white_label feature."""
from __future__ import annotations

from urllib.parse import quote

from app.models.pricing import Plan, PlanVersion
from app.services.branding_service import on_color
from tests.test_oauth_flow import _authorize_url, _dev_app, _hosted_login, oauth_env  # noqa: F401 (fixture)
from tests.test_orders import _plan, admin  # noqa: F401 (admin is a fixture)

BRAND = {"brand_display_name": "Acme Wellness", "brand_logo_url": "https://cdn.acme.example/logo.png",
         "brand_primary_color": "#e11d48"}


def _white_label_plan(db_session):
    _plan(db_session, "brand_o")
    pv = db_session.get(PlanVersion, db_session.query(Plan).filter(Plan.code == "brand_o").one().current_version_id)
    pv.features_json = {"white_label": True}
    db_session.commit()


def test_branding_needs_the_plan_feature_and_shows_on_sign_in_and_consent(oauth_env, db_session, admin):  # noqa: F811
    client = oauth_env
    app, org_id, h = _dev_app(client, ["profile:read"])
    org_url = f"/api/v1/developer/organizations/{org_id}"
    assert client.get(org_url, headers=h).json()["white_label"] is False

    refused = client.patch(org_url, headers=h, json=BRAND)
    assert refused.status_code == 403 and refused.json()["error"]["code"] == "plan_feature_required"
    assert client.patch(org_url, headers=h, json={"brand_display_name": ""}).status_code == 200  # clearing is fine
    assert client.patch(org_url, headers=h, json={"brand_primary_color": "red; x:y"}).status_code == 422
    assert client.patch(org_url, headers=h, json={"brand_logo_url": "javascript:alert(1)"}).status_code == 422

    _white_label_plan(db_session)
    granted = client.post("/api/v1/platform/billing/subscriptions", headers=admin,
                          json={"org_id": org_id, "plan_code": "brand_o", "interval": "month"})
    assert granted.status_code == 201, granted.text
    saved = client.patch(org_url, headers=h, json=BRAND)
    assert saved.status_code == 200, saved.text
    assert saved.json()["white_label"] is True and saved.json()["brand_primary_color"] == "#e11d48"

    # The sign-in and sign-up pages an app sends people to carry the organization's brand.
    url = _authorize_url(app["client_id"], scope="profile:read")
    login = client.get(f"/account/login?next={quote(url, safe='')}")
    assert "<title>Sign in — Acme Wellness</title>" in login.text
    assert "Sign in to continue to Acme Wellness." in login.text
    assert 'src="https://cdn.acme.example/logo.png"' in login.text and "--brand: #e11d48; --on-brand: #ffffff" in login.text
    assert "secured by Vhealth" in login.text
    signup = client.get(f"/account/signup?next={quote(url, safe='')}")
    assert "Create an account to use Acme Wellness." in signup.text
    plain = client.get("/account/login")
    assert "Acme Wellness" not in plain.text
    assert "--brand: #" not in plain.text

    consent_url = _hosted_login(client, "brand-user@example.com", url)
    consent = client.get(consent_url)
    assert "Allow Acme Coach — Acme Wellness" in consent.text and "--brand: #e11d48" in consent.text

    # The plan ends: the pages go back to the plain look, and the saved branding waits.
    from app.models.billing import Subscription
    sub = db_session.query(Subscription).filter(Subscription.owner_id == org_id).one()
    sub.status = "canceled"
    db_session.commit()
    again = client.get(f"/account/login?next={quote(url, safe='')}")
    assert "Acme Wellness" not in again.text
    assert "--brand: #" not in again.text
    assert client.get(org_url, headers=h).json()["brand_display_name"] == "Acme Wellness"


def test_button_text_reads_on_light_and_dark_colours():
    assert on_color("#ffff00") == "#000000" and on_color("#000080") == "#ffffff"
