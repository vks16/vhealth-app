"""Admin panel: organizations created for customers, organization and user detail, the payments
list, handing an organization to a new owner, accounts that are disabled (never deleted), and the rule that
anything with money attached is archived, never deleted."""
from __future__ import annotations

from app.models.billing import Order, Subscription
from app.models.oauth import DeveloperApp
from app.models.organization import OrganizationInvite
from app.models.platform import User
from app.models.support import SupportTicket
from app.models.system import AuditLog, EmailLog
from tests.test_billing import _signup_and_login
from tests.test_orders import _checkout, _org, _paid, _plan, admin  # noqa: F401 (admin is a fixture)

PW = "StrongPass123!"


def test_admin_creates_an_organization_for_a_customer(client, db_session, admin):  # noqa: F811
    url = "/api/v1/platform/organizations"
    body = {"name": "Kumar Clinics", "owner_email": "Kumar@Example.com", "billing_country": "IN"}
    missing = client.post(url, headers=admin, json=body)
    assert missing.status_code == 404 and missing.json()["error"]["code"] == "owner_not_found"

    customer_h = {"Authorization": f"Bearer {_signup_and_login(client, 'kumar@example.com')}"}
    made = client.post(url, headers=admin, json=body)
    assert made.status_code == 201, made.text
    org = made.json()
    assert org["name"] == "Kumar Clinics" and org["members"] == [
        {"user_id": org["created_by"], "email": "kumar@example.com", "role": "owner", "account_status": "active"}]
    assert org["subscription"] is None and org["orders"] == [] and org["open_tickets"] == 0
    assert db_session.query(AuditLog).filter(AuditLog.action == "org_created_for_customer").count() == 1
    mine = client.get("/api/v1/developer/organizations", headers=customer_h).json()
    assert [o["name"] for o in mine] == ["Kumar Clinics"] and mine[0]["my_role"] == "owner"
    assert client.post(url, headers=customer_h, json=body).status_code == 403

    user = client.get(f"/api/v1/platform/users/{org['created_by']}", headers=admin).json()
    assert user["organizations"] == [{"id": org["id"], "name": "Kumar Clinics", "role": "owner"}]


def test_organization_detail_and_payments_list(client, db_session, admin):  # noqa: F811
    _plan(db_session)
    org_id, h = _org(client, "payer@example.com")
    order_id = _checkout(client, org_id, h).json()["order_id"]
    _paid(client, org_id, h, order_id, amount="2499")
    client.post(f"/api/v1/platform/billing/orders/{order_id}/approve", headers=admin, json={})
    other_id, other_h = _org(client, "other-payer@example.com")
    _checkout(client, other_id, other_h)

    orders = client.get("/api/v1/platform/billing/orders", headers=admin).json()
    assert orders["total"] == 2
    paid = client.get("/api/v1/platform/billing/orders?status=paid", headers=admin).json()["items"]
    assert [(o["id"], o["owner_name"], o["plan_name"], o["buyer_email"], o["amount"]) for o in paid] == \
        [(order_id, "Org payer@example.com", "Growth", "payer@example.com", 249900)]
    assert paid[0]["ticket_id"] and paid[0]["method_label"] == "UPI"
    assert client.get(f"/api/v1/platform/billing/orders?owner_id={other_id}", headers=admin).json()["items"][0]["status"] == "pending"
    assert client.get("/api/v1/platform/billing/orders", headers=h).status_code == 403

    detail = client.get(f"/api/v1/platform/organizations/{org_id}", headers=admin).json()
    assert detail["subscription"]["plan_name"] == "Growth" and detail["subscription"]["status"] == "active"
    assert [o["id"] for o in detail["orders"]] == [order_id] and detail["members"][0]["email"] == "payer@example.com"
    listed = {o["id"]: o["plan"] for o in client.get("/api/v1/platform/organizations", headers=admin).json()["items"]}
    assert listed[org_id] == {"name": "Growth", "status": "active"} and listed[other_id] is None


def test_money_is_archived_never_deleted(client, db_session, admin):  # noqa: F811
    plan_id = _plan(db_session, "unsold_o")
    _plan(db_session)
    org_id, h = _org(client, "leaver@example.com")
    order_id = _checkout(client, org_id, h).json()["order_id"]
    ticket_id = _paid(client, org_id, h, order_id, amount="2124").json()["ticket_id"]

    # A plan with only an unpaid order is still kept; one nobody touched can go.
    growth = db_session.get(Order, order_id).plan_version_id
    from app.models.pricing import PlanVersion
    growth_plan = db_session.get(PlanVersion, growth).plan_id
    kept = client.delete(f"/api/v1/platform/plans/{growth_plan}", headers=admin)
    assert kept.status_code == 409 and kept.json()["error"]["details"] == {"subscriptions": 0, "orders": 1}
    assert client.delete(f"/api/v1/platform/plans/{plan_id}", headers=admin).status_code == 204

    # Deleting the organization waits for the payment decision, then archives it: money records stay.
    base = f"/api/v1/developer/organizations/{org_id}"
    app = client.post(f"{base}/apps", headers=h, json={
        "name": "Leaver app", "redirect_uris": ["https://a.example/cb"], "scopes": ["profile:read"]}).json()
    client.post(f"{base}/invites", headers=h, json={"email": "never@example.com", "role": "developer"})
    url = f"/api/v1/platform/organizations/{org_id}"
    held = client.delete(url, headers=admin)
    assert held.status_code == 409 and held.json()["error"]["code"] == "payment_awaiting_approval"
    client.post(f"/api/v1/platform/billing/orders/{order_id}/approve", headers=admin, json={})
    assert client.delete(url, headers=h).status_code == 403
    assert client.delete(url, headers=admin).json() == {"status": "deleted"}

    db_session.expire_all()
    sub = db_session.query(Subscription).filter(Subscription.owner_id == org_id).one()
    assert sub.status == "canceled" and sub.ended_at is not None
    assert db_session.get(Order, order_id).status == "paid" and db_session.get(SupportTicket, ticket_id) is not None
    assert db_session.get(DeveloperApp, app["id"]).status == "disabled"
    assert db_session.query(OrganizationInvite).filter(OrganizationInvite.org_id == org_id).count() == 0
    assert db_session.query(AuditLog).filter(AuditLog.action == "org_deleted").count() == 1
    assert client.get("/api/v1/developer/organizations", headers=h).json() == []
    assert client.get(base, headers=h).status_code == 404
    gone = client.get(url, headers=admin).json()
    assert gone["status"] == "deleted" and gone["deleted_at"] and gone["orders"][0]["id"] == order_id
    listed = "/api/v1/platform/organizations"
    assert org_id not in [o["id"] for o in client.get(listed, headers=admin).json()["items"]]
    assert [o["id"] for o in client.get(f"{listed}?status=deleted", headers=admin).json()["items"]] == [org_id]
    assert client.post(f"{url}/suspend", headers=admin).json()["error"]["code"] == "org_deleted"
    assert client.post(f"{url}/owner", headers=admin, json={"email": "leaver@example.com"}).status_code == 409


def test_people_disable_their_account_and_admins_hand_the_organization_over(client, db_session, admin):  # noqa: F811
    org_id, h = _org(client, "leaver@example.com")
    me = db_session.query(User).filter(User.email == "leaver@example.com").one().id
    assert client.post("/api/v1/account/disable", headers=h, json={"password": "wrong"}).status_code == 401
    assert client.post("/api/v1/account/disable", headers=h, json={"password": PW}).status_code == 204
    db_session.expire_all()
    assert (db_session.get(User, me).status, db_session.get(User, me).is_active) == ("disabled", False)
    assert db_session.query(EmailLog).filter(EmailLog.template == "account_disabled").one().to_email == "leaver@example.com"
    assert db_session.query(AuditLog).filter(AuditLog.action == "account_disabled").count() == 1
    assert client.get("/api/v1/auth/me", headers=h).status_code == 401
    refused = client.post("/api/v1/account/login", json={"email": "leaver@example.com", "password": PW})
    assert refused.status_code == 403 and refused.json()["error"]["code"] == "account_disabled"
    assert "support@example.com" in refused.json()["error"]["message"]

    # The organization is kept, owned by a disabled account, until an admin hands it over.
    url = f"/api/v1/platform/organizations/{org_id}/owner"
    org = client.get(f"/api/v1/platform/organizations/{org_id}", headers=admin).json()
    assert org["members"] == [{"user_id": me, "email": "leaver@example.com", "role": "owner", "account_status": "disabled"}]
    assert client.post(url, headers=admin, json={"email": "nobody@example.com"}).status_code == 404
    assert client.post(url, headers=admin, json={"email": "leaver@example.com"}).json()["error"]["code"] == "owner_inactive"
    heir_h = {"Authorization": f"Bearer {_signup_and_login(client, 'heir@example.com')}"}
    assert client.post(url, headers=heir_h, json={"email": "heir@example.com"}).status_code == 403
    handed = client.post(url, headers=admin, json={"email": "Heir@Example.com"})
    assert handed.status_code == 200, handed.text
    assert {(m["email"], m["role"]) for m in handed.json()["members"]} == {("leaver@example.com", "admin"), ("heir@example.com", "owner")}
    assert client.get("/api/v1/developer/organizations", headers=heir_h).json()[0]["my_role"] == "owner"
    assert db_session.query(EmailLog).filter(EmailLog.template == "org_owner_assigned").one().to_email == "heir@example.com"
    assert db_session.query(AuditLog).filter(AuditLog.action == "org_owner_assigned").count() == 1

    # They ask for it back: an admin reactivates it and they're told; DELETE /account only disables too.
    assert client.post(f"/api/v1/platform/users/{me}/reactivate", headers=admin).json() == {"status": "active"}
    assert db_session.query(EmailLog).filter(EmailLog.template == "account_reactivated").one().to_email == "leaver@example.com"
    back = client.post("/api/v1/account/login", json={"email": "leaver@example.com", "password": PW})
    assert back.status_code == 200
    again = {"Authorization": f"Bearer {back.json()['access_token']}"}
    assert client.request("DELETE", "/api/v1/account", headers=again, json={"password": PW}).status_code == 204
    db_session.expire_all()
    assert db_session.get(User, me).status == "disabled" and db_session.get(User, me).email == "leaver@example.com"
