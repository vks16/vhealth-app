"""Two-level support: end users write to the organization behind an app (app token or the
account page); the organization answers in the console or escalates to VHealth; developers' own tickets go
to VHealth. Internal notes stay with their side."""
from __future__ import annotations

import re

import pytest

from app.core.config import get_settings
from tests.conftest import queued_email
from tests.test_oauth_flow import _authorize_url, _code_from, _consent, _dev_app, _exchange, _hosted_login, oauth_env  # noqa: F401

DEV = "dev-oauth@example.com"
END_USER = "end-user@example.com"


@pytest.fixture
def env(oauth_env, admin_token, monkeypatch):  # noqa: F811
    monkeypatch.setenv("PLATFORM_ADMIN_EMAILS", "staff@example.com")
    get_settings.cache_clear()
    client = oauth_env
    app, org_id, dev_h = _dev_app(client, ["profile:read"])
    url = _authorize_url(app["client_id"], scope="profile:read")
    _hosted_login(client, END_USER, url)
    tokens = _exchange(client, app, _code_from(_consent(client, url)[1])["code"][0]).json()
    yield client, org_id, dev_h, {"Authorization": f"Bearer {tokens['access_token']}"}, {"Authorization": f"Bearer {admin_token}"}
    get_settings.cache_clear()


def test_end_user_ticket_answered_escalated_and_answered_by_staff(env):
    client, org_id, dev_h, user_h, admin_h = env
    org_url = f"/api/v1/developer/organizations/{org_id}/support/tickets"

    made = client.post("/api/v1/support/tickets", headers=user_h, json={"subject": "Sync stuck", "body": "Meals don't show."})
    assert made.status_code == 201, made.text
    t = made.json()
    assert (t["level"], t["from_end_user"], t["app_name"], t["requester_email"]) == ("organization", True, "Acme Coach", None)
    new_mail = queued_email(DEV, "ticket_new")
    assert END_USER in new_mail.body_text and f"/support/{t['id']}?org={org_id}" in new_mail.body_text

    # The organization sees it under its users' tickets, not VHealth's inbox.
    assert [r["id"] for r in client.get(f"{org_url}?from_users=true", headers=dev_h).json()] == [t["id"]]
    assert client.get(org_url, headers=dev_h).json() == []
    assert t["id"] not in [r["id"] for r in client.get("/api/v1/platform/support/tickets", headers=admin_h).json()]
    assert t["id"] in [r["id"] for r in client.get("/api/v1/platform/support/tickets?level=organization", headers=admin_h).json()]
    assert client.get(f"{org_url}/{t['id']}", headers=dev_h).json()["requester_email"] == END_USER

    # Org answers (emailed to the end user) and keeps an internal note to itself.
    client.post(f"{org_url}/{t['id']}/reply", headers=dev_h, json={"body": "Try signing in again."})
    client.post(f"{org_url}/{t['id']}/reply", headers=dev_h, json={"body": "Looks like a token bug", "is_internal_note": True})
    reply_mail = queued_email(END_USER, "ticket_reply")
    assert "Acme Health replied" in reply_mail.subject and f"/account/support/{t['public_id']}" in reply_mail.body_text
    seen = client.get(f"/api/v1/support/tickets/{t['public_id']}", headers=user_h).json()
    assert [m["author_type"] for m in seen["messages"]] == ["customer", "organization"]

    # Resolved, then the end user's reply reopens it and emails the organization.
    assert client.post(f"{org_url}/{t['id']}/status", headers=dev_h, json={"status": "resolved"}).json()["status"] == "resolved"
    again = client.post(f"/api/v1/support/tickets/{t['public_id']}/messages", headers=user_h, json={"body": "Still broken."})
    assert again.json()["status"] == "open"
    assert "Still broken." in queued_email(DEV, "ticket_reply").body_text

    # Escalate: staff get it with the org's note; the end user never sees that note.
    esc = client.post(f"{org_url}/{t['id']}/escalate", headers=dev_h, json={"note": "Server-side sync issue?"})
    assert esc.status_code == 200, esc.text
    assert esc.json()["level"] == "platform" and esc.json()["escalated_at"]
    assert "Server-side sync issue?" in queued_email("staff@example.com", "ticket_escalated").body_text
    assert client.post(f"{org_url}/{t['id']}/escalate", headers=dev_h, json={}).json()["error"]["code"] == "already_escalated"
    assert client.post(f"{org_url}/{t['id']}/status", headers=dev_h, json={"status": "closed"}).status_code == 409
    inbox = client.get("/api/v1/platform/support/tickets", headers=admin_h).json()
    assert next(r for r in inbox if r["id"] == t["id"])["escalated"] is True

    staff_view = client.get(f"/api/v1/platform/support/tickets/{t['id']}", headers=admin_h).json()
    assert sum(m["is_internal_note"] for m in staff_view["messages"]) == 2  # the org's note and the escalation note
    client.post(f"/api/v1/platform/support/tickets/{t['id']}/reply", headers=admin_h, json={"body": "staff only", "is_internal_note": True})
    client.post(f"/api/v1/platform/support/tickets/{t['id']}/reply", headers=admin_h, json={"body": "Fixed on our side."})
    assert "VHealth support replied" in queued_email(END_USER, "ticket_reply").subject
    org_view = client.get(f"{org_url}/{t['id']}", headers=dev_h).json()
    assert "staff only" not in str(org_view) and "Fixed on our side." in str(org_view) and "token bug" in str(org_view)
    user_view = client.get(f"/api/v1/support/tickets/{t['public_id']}", headers=user_h).json()
    assert [m["author_type"] for m in user_view["messages"]] == ["customer", "organization", "customer", "agent"]
    assert client.get("/api/v1/support/tickets", headers=user_h).json()[0]["public_id"] == t["public_id"]


def test_developer_tickets_go_to_vhealth_and_access_rules(env):
    client, org_id, dev_h, user_h, admin_h = env
    org_url = f"/api/v1/developer/organizations/{org_id}/support/tickets"
    own = client.post(org_url, headers=dev_h, json={"subject": "Raise my limits", "body": "Please."}).json()
    assert own["id"] in [r["id"] for r in client.get("/api/v1/platform/support/tickets", headers=admin_h).json()]
    assert client.get(f"{org_url}?from_users=true", headers=dev_h).json() == []
    assert client.post(f"{org_url}/{own['id']}/escalate", headers=dev_h, json={}).json()["error"]["code"] == "not_escalatable"
    client.post(f"/api/v1/platform/support/tickets/{own['id']}/reply", headers=admin_h, json={"body": "Done."})
    assert f"/support/{own['id']}?org={org_id}" in queued_email(DEV, "ticket_reply").body_text
    mine = client.post(f"{org_url}/{own['id']}/reply", headers=dev_h, json={"body": "Thanks"}).json()
    assert [m["author_type"] for m in mine["messages"]] == ["customer", "agent", "customer"]

    # Session tokens can't use the end-user API; other organizations and users can't see the ticket.
    assert client.get("/api/v1/support/tickets", headers=dev_h).json()["error"]["code"] == "app_token_required"
    assert client.get(f"/api/v1/support/tickets/{own['public_id']}", headers=user_h).status_code == 404
    client.post("/api/v1/account/signup", json={"email": "other@example.com", "password": "StrongPass123!", "full_name": "O"})
    other = client.post("/api/v1/account/login", json={"email": "other@example.com", "password": "StrongPass123!"}).json()
    other_h = {"Authorization": f"Bearer {other['access_token']}"}
    other_org = client.post("/api/v1/developer/organizations", json={"name": "Other"}, headers=other_h).json()["id"]
    assert client.get(f"{org_url}/{own['id']}", headers=other_h).status_code == 403
    assert client.get(f"/api/v1/developer/organizations/{other_org}/support/tickets/{own['id']}", headers=other_h).status_code == 404


def test_account_page_help_with_an_app(env):
    client, org_id, dev_h, _, _ = env
    account = client.get("/account")
    assert "Get help" in account.text and "Help with an app" in account.text
    page = client.get("/account/support")
    assert "Acme Coach (by Acme Health)" in page.text and END_USER in page.text
    csrf = re.search(r'name="csrf" value="([^"]+)"', page.text).group(1)
    app_id = int(re.search(r'<option value="(\d+)"', page.text).group(1))

    assert "Choose one of your connected apps" in client.post("/account/support", data={
        "csrf": csrf, "app_id": app_id + 999, "subject": "x", "body": "y"}).text
    assert "Please try again" in client.post("/account/support", data={
        "csrf": "forged", "app_id": app_id, "subject": "x", "body": "y"}).text
    sent = client.post("/account/support", data={"csrf": csrf, "app_id": app_id, "subject": "Export help",
                                                  "body": "How do I export?"}, follow_redirects=False)
    assert sent.status_code == 303
    thread_url = sent.headers["location"]
    public_id = thread_url.rsplit("/", 1)[1]
    [row] = client.get(f"/api/v1/developer/organizations/{org_id}/support/tickets?from_users=true", headers=dev_h).json()
    assert row["public_id"] == public_id and row["app_name"] == "Acme Coach"
    client.post(f"/api/v1/developer/organizations/{org_id}/support/tickets/{row['id']}/reply", headers=dev_h,
                json={"body": "Settings, then Export."})
    client.post(f"/api/v1/developer/organizations/{org_id}/support/tickets/{row['id']}/reply", headers=dev_h,
                json={"body": "secret org note", "is_internal_note": True})
    thread = client.get(thread_url)
    assert "How do I export?" in thread.text and "Settings, then Export." in thread.text and "Acme Health" in thread.text
    assert "secret org note" not in thread.text
    assert client.post(thread_url, data={"csrf": csrf, "body": "Thanks!"}, follow_redirects=False).status_code == 303
    assert "Thanks!" in client.get(thread_url).text
    assert public_id in client.get("/account/support").text
