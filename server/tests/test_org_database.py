"""An organization's own database: set up by an admin for a plan with own_database; health data
written through the organization's apps lives there, the person's own data stays on the platform."""
from __future__ import annotations

import socket

from sqlalchemy import create_engine, text

from app.core.security import encrypt_secret
from app.models.domain import MealLog
from app.models.organization import Organization
from app.models.pricing import Plan, PlanVersion
from app.models.system import AuditLog
from app.services import storage_service
from tests.test_oauth_flow import _authorize_url, _code_from, _consent, _dev_app, _exchange, _hosted_login, oauth_env  # noqa: F401
from tests.test_orders import _org, _plan, admin  # noqa: F401 (admin is a fixture)

SECRET = "postgresql+psycopg://vhealth:supersecret@db.public.example:5432/health"


def _own_database_plan(client, db_session, admin, org_id):  # noqa: F811
    _plan(db_session, "scale_o")
    plan = db_session.query(Plan).filter(Plan.code == "scale_o").one()
    db_session.get(PlanVersion, plan.current_version_id).features_json = {"own_database": True}
    db_session.commit()
    granted = client.post("/api/v1/platform/billing/subscriptions", headers=admin,
                          json={"org_id": org_id, "plan_code": "scale_o", "interval": "month"})
    assert granted.status_code == 201, granted.text


def test_admin_sets_up_and_removes_an_organizations_database(client, db_session, admin, monkeypatch):  # noqa: F811
    org_id, h = _org(client, "own-db@example.com")
    url = f"/api/v1/platform/organizations/{org_id}/database"
    free = client.put(url, headers=admin, json={"url": SECRET})
    assert free.status_code == 409 and free.json()["error"]["code"] == "plan_feature_required"
    _own_database_plan(client, db_session, admin, org_id)
    assert client.get(f"/api/v1/platform/organizations/{org_id}", headers=admin).json()["own_database_allowed"] is True
    assert client.put(url, headers=h, json={"url": SECRET}).status_code == 403

    real = socket.getaddrinfo

    def resolves_to(ip):
        """Fake DNS for the customer's host only (the test database may be on localhost)."""
        return lambda host, port, *a, **k: ([(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, port))]
                                            if host == "db.public.example" else real(host, port, *a, **k))

    monkeypatch.setattr(socket, "getaddrinfo", resolves_to("169.254.169.254"))
    assert client.put(url, headers=admin, json={"url": SECRET}).json()["error"]["code"] == "ssrf_blocked"

    monkeypatch.setattr(socket, "getaddrinfo", resolves_to("93.184.216.34"))
    def _down(_url):
        raise ConnectionRefusedError("connection to db.public.example refused for vhealth:supersecret")
    monkeypatch.setattr(storage_service, "get_byo_session_factory", _down)
    down = client.put(url, headers=admin, json={"url": SECRET})
    assert down.status_code == 422 and down.json()["error"]["code"] == "database_unreachable" and "supersecret" not in down.text

    connected = []
    monkeypatch.setattr(storage_service, "get_byo_session_factory", connected.append)
    ok = client.put(url, headers=admin, json={"url": SECRET})
    assert ok.status_code == 200, ok.text
    assert ok.json()["own_database"] == "db.public.example" and "supersecret" not in ok.text and connected == [SECRET]
    db_session.expire_all()
    assert "supersecret" not in db_session.get(Organization, org_id).database_url_encrypted
    audit = db_session.query(AuditLog).filter(AuditLog.action == "org_database_set").one()
    assert "supersecret" not in str(audit.after_json) and "db.public.example" in str(audit.after_json)
    assert client.get(f"/api/v1/developer/organizations/{org_id}", headers=h).json()["own_database"] is True

    gone = client.delete(url, headers=admin)
    assert gone.status_code == 200 and gone.json()["own_database"] is None
    assert db_session.query(AuditLog).filter(AuditLog.action == "org_database_removed").count() == 1


def test_app_data_lives_in_the_organizations_database(oauth_env, db_session, tmp_path):
    client = oauth_env
    app, org_id, _ = _dev_app(client, ["nutrition:read", "nutrition:write", "mcp"])
    customer_db = tmp_path / "org.db"
    # A file the URL checks would refuse: this exercises the routing, not the validation.
    db_session.get(Organization, org_id).database_url_encrypted = encrypt_secret(f"sqlite:///{customer_db}")
    db_session.commit()

    url = _authorize_url(app["client_id"], scope="nutrition:read nutrition:write mcp")
    _hosted_login(client, "app-user@example.com", url)
    tokens = _exchange(client, app, _code_from(_consent(client, url)[1])["code"][0]).json()
    app_h = {"Authorization": f"Bearer {tokens['access_token']}"}

    meal = client.post("/api/v1/meals", headers=app_h, json={"items": [{"cleaned_food_name": "Oats", "calories_kcal": 300}]})
    assert meal.status_code == 201, meal.text
    mcp = client.post("/mcp", headers=app_h, json={"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {
        "name": "log_meal_structured", "arguments": {"meal_category": "lunch", "items": [{"cleaned_food_name": "Dal", "calories_kcal": 250}]}}})
    assert mcp.status_code == 200 and not mcp.json()["result"].get("isError"), mcp.text
    assert db_session.query(MealLog).count() == 0  # nothing on the platform
    with create_engine(f"sqlite:///{customer_db}").connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM meal_logs")).scalar() == 2
    assert client.get("/api/v1/meals", headers=app_h).json()["total"] == 2

    # The same person signed in themselves sees their own (platform) data, not the organization's.
    own = client.post("/api/v1/account/login", json={"email": "app-user@example.com", "password": "StrongPass123!"}).json()
    assert client.get("/api/v1/meals", headers={"Authorization": f"Bearer {own['access_token']}"}).json()["total"] == 0
