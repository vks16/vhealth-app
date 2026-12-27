"""Who may buy for an organization, and the GSTIN kept for invoices."""
from __future__ import annotations

from tests.test_billing import _signup_and_login
from tests.test_coupons import _plan, _user_id


def _member(client, db_session, org_id, email, role):
    """Sign up ``email`` and add them to the organization with ``role``; returns their headers."""
    from app.models.organization import OrganizationMember
    h = {"Authorization": f"Bearer {_signup_and_login(client, email)}"}
    db_session.add(OrganizationMember(org_id=org_id, user_id=_user_id(db_session, email), role=role, status="active"))
    db_session.commit()
    return h


def test_owner_admin_and_billing_members_can_buy_developers_and_viewers_cant(client, db_session, admin_token):
    client.put("/api/v1/platform/billing/payment-methods/upi", headers={"Authorization": f"Bearer {admin_token}"},
               json={"values": {"vpa": "pay@okaxis", "payee_name": "Example Studio"}})
    _plan(db_session, "roles_c")
    owner = {"Authorization": f"Bearer {_signup_and_login(client, 'owner@example.com')}"}
    org_id = client.post("/api/v1/developer/organizations", json={"name": "Acme", "billing_country": "IN"}, headers=owner).json()["id"]

    def checkout(h):
        return client.post(f"/api/v1/developer/organizations/{org_id}/billing/checkout", headers=h,
                           json={"org_id": org_id, "plan_code": "roles_c", "interval": "month"})

    from app.models.organization import OrganizationMember
    h = _member(client, db_session, org_id, "staff@example.com", "developer")
    staff = db_session.query(OrganizationMember).filter(OrganizationMember.user_id == _user_id(db_session, "staff@example.com")).one()
    for role, allowed in (("developer", False), ("viewer", False), ("billing", True), ("admin", True)):
        staff.role = role
        db_session.commit()
        listed = client.get("/api/v1/developer/organizations", headers=h).json()[0]
        assert listed["my_role"] == role and listed["can_manage_billing"] is allowed
        resp = checkout(h)
        if allowed:
            assert resp.json()["status"] == "pending"  # each new checkout replaces the unpaid order
        else:
            assert resp.status_code == 403 and "billing members" in resp.json()["error"]["message"]
    assert checkout(owner).json()["status"] == "pending"


def test_gstin_is_validated_kept_and_frozen_into_orders(client, db_session, admin_token):
    client.put("/api/v1/platform/billing/payment-methods/upi", headers={"Authorization": f"Bearer {admin_token}"},
               json={"values": {"vpa": "pay@okaxis", "payee_name": "Example Studio"}})
    _plan(db_session, "gst_c")
    h = {"Authorization": f"Bearer {_signup_and_login(client, 'gst@example.com')}"}
    bad = client.post("/api/v1/developer/organizations", headers=h, json={"name": "Bad", "billing_country": "IN", "gstin": "123"})
    assert bad.status_code == 422 and bad.json()["error"]["code"] == "invalid_gstin"
    abroad = client.post("/api/v1/developer/organizations", headers=h,
                         json={"name": "US Co", "billing_country": "US", "gstin": "27ABCDE1234F1Z0"})
    assert abroad.json()["error"]["code"] == "invalid_gstin"

    org = client.post("/api/v1/developer/organizations", headers=h,
                      json={"name": "Desi Co", "billing_country": "in", "gstin": "27abcde1234f1z0"}).json()
    assert org["gstin"] == "27ABCDE1234F1Z0" and org["billing_country"] == "IN" and org["my_role"] == "owner"
    order_id = client.post(f"/api/v1/developer/organizations/{org['id']}/billing/checkout", headers=h,
                           json={"org_id": org["id"], "plan_code": "gst_c", "interval": "month"}).json()["order_id"]
    order = client.get(f"/api/v1/developer/organizations/{org['id']}/billing/orders/{order_id}", headers=h).json()
    assert order["snapshot"]["owner"]["gstin"] == "27ABCDE1234F1Z0"

    cleared = client.patch(f"/api/v1/developer/organizations/{org['id']}", headers=h, json={"gstin": ""}).json()
    assert cleared["gstin"] is None
