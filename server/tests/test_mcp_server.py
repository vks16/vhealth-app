from __future__ import annotations

import json

from app.models.platform import UsageMeter
from app.services import llm_service
from tests.conftest import auth_headers, register_user


def _rpc(client, headers, method, params=None, req_id=1):
    return client.post(
        "/mcp",
        headers=headers,
        json={"jsonrpc": "2.0", "id": req_id, "method": method, "params": params or {}},
    )


def test_mcp_auth_scopes_tools_no_llm_and_quota(client, db_session, monkeypatch):
    async def _forbid_llm(*_args, **_kwargs):
        raise AssertionError("These MCP tools must never call the server LLM")

    monkeypatch.setattr(llm_service, "_call_openai_compat", _forbid_llm)

    user = register_user(client, "mcpuser@example.com", "StrongPass123!")
    jwt_h = auth_headers(user["access_token"])

    # Unauthenticated -> 401
    assert _rpc(client, {}, "tools/list").status_code == 401

    # PAT without mcp scope -> 403
    no_mcp_pat = client.post(
        "/api/v1/auth/tokens",
        headers=jwt_h,
        json={"name": "No MCP", "scopes": ["dashboard:read"]},
    ).json()["token"]
    assert _rpc(client, auth_headers(no_mcp_pat), "tools/list").status_code == 403

    # PAT with mcp scope -> 200
    mcp_pat = client.post(
        "/api/v1/auth/tokens",
        headers=jwt_h,
        json={"name": "Claude Desktop", "scopes": ["mcp"]},
    ).json()["token"]
    mcp_h = auth_headers(mcp_pat)

    init = _rpc(client, mcp_h, "initialize")
    assert init.status_code == 200
    assert init.json()["result"]["serverInfo"]["name"] == "vhealth-mcp"

    listed = _rpc(client, mcp_h, "tools/list")
    assert listed.status_code == 200
    tools = listed.json()["result"]["tools"]
    tool_names = {t["name"] for t in tools}
    for expected in (
        "get_profile",
        "update_profile",
        "log_meal_structured",
        "log_meal_nutrients",
        "update_meal_item",
        "list_meals",
        "log_exercise",
        "list_exercises",
        "log_body_metric",
        "list_body_metrics",
        "log_habit",
        "list_habits",
        "get_daily_summary",
        "get_dashboard",
    ):
        assert expected in tool_names

    # Verify user_id is NEVER present in any MCP tool schema
    for tool in tools:
        assert "user_id" not in tool["inputSchema"].get("properties", {})

    # Attempting to pass user_id fails cleanly
    spoof = _rpc(
        client,
        mcp_h,
        "tools/call",
        {"name": "get_profile", "arguments": {"user_id": 999}},
    )
    assert spoof.status_code == 200
    assert spoof.json()["result"]["isError"] is True

    # Log structured meal + exercise via MCP
    meal_call = _rpc(
        client,
        mcp_h,
        "tools/call",
        {
            "name": "log_meal_structured",
            "arguments": {
                "meal_category": "dinner",
                "items": [{"cleaned_food_name": "grilled paneer", "calories_kcal": 320, "protein_g": 24}],
            },
        },
    )
    assert meal_call.status_code == 200
    meal_res = json.loads(meal_call.json()["result"]["content"][0]["text"])
    assert meal_res["meal"]["client_channel"] == "mcp"
    assert meal_res["daily"]["intake"]["calories_kcal"] == 320.0

    ex_call = _rpc(
        client,
        mcp_h,
        "tools/call",
        {
            "name": "log_exercise",
            "arguments": {"activity_type": "cardio", "activity_name": "cycling", "calories_burned_kcal": 200},
        },
    )
    assert ex_call.status_code == 200
    ex_res = json.loads(ex_call.json()["result"]["content"][0]["text"])
    assert ex_res["client_channel"] == "mcp"

    # Dashboard & summary reads via MCP
    dash_call = _rpc(client, mcp_h, "tools/call", {"name": "get_dashboard", "arguments": {}})
    assert dash_call.status_code == 200
    dash_res = json.loads(dash_call.json()["result"]["content"][0]["text"])
    assert dash_res["summary"]["totals"]["net_calories_kcal"] == 120.0

    # Premium MCP tool on Free user returns premium_required error
    prem_tool = _rpc(client, mcp_h, "tools/call", {"name": "get_server_recommendations", "arguments": {}})
    assert prem_tool.status_code == 200
    assert prem_tool.json()["result"]["isError"] is True
    assert "premium_required" in prem_tool.json()["result"]["content"][0]["text"]

    # Usage meter tracked MCP calls (5 calls made above)
    usage = client.get("/api/v1/usage", headers=jwt_h).json()
    assert usage["meters"]["mcp_calls_month"] == 5

    # Exceeding monthly Free limit (1,500) returns 429 mcp_quota_exceeded
    meter = db_session.query(UsageMeter).filter(UsageMeter.user_id == user["user"]["id"]).first()
    meter.mcp_calls_month = 1500
    db_session.commit()

    quota_hit = _rpc(client, mcp_h, "tools/call", {"name": "get_profile", "arguments": {}})
    assert quota_hit.status_code == 429
    assert quota_hit.json()["error"]["code"] == "mcp_quota_exceeded"
