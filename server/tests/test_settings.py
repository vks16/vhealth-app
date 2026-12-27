from __future__ import annotations


def test_set_and_get_setting(client, admin_token):
    headers = {"Authorization": f"Bearer {admin_token}"}

    resp = client.put("/api/v1/platform/settings/trial_days", json={
        "value": {"value": 14},
        "value_type": "int",
        "category": "trial",
    }, headers=headers)
    assert resp.status_code == 200
    assert resp.json()["version"] >= 1

    resp = client.get("/api/v1/platform/settings/trial_days", headers=headers)
    assert resp.status_code == 200


def test_list_settings(client, admin_token):
    headers = {"Authorization": f"Bearer {admin_token}"}
    resp = client.get("/api/v1/platform/settings", headers=headers)
    assert resp.status_code == 200
    assert isinstance(resp.json(), list)


def test_audit_service(client):
    from app.services.audit_service import record
    from app.db.session import get_platform_session_factory
    db = get_platform_session_factory()()
    try:
        entry = record(db, "user", 1, "test_action", target_type="test", target_id=1)
        assert entry.id is not None
        assert entry.action == "test_action"
    finally:
        db.close()
