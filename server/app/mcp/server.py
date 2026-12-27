"""The MCP endpoint (/mcp): JSON-RPC ``tools/list`` and ``tools/call`` over the same services as the REST API."""
from __future__ import annotations

import json
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, Request, Response, status
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import ValidationError
from sqlalchemy.orm import Session

from app.api.deps import authenticate_bearer, enforce_scope, get_client_ip, get_platform_db, record_app_traffic
from app.core.config import get_settings
from app.core.errors import VhealthError
from app.core.rate_limit import rate_limiter
from app.schemas.exercises import ExerciseCreate
from app.schemas.meals import MealItemPatch, MealNutrientsCreate, MealStructuredCreate
from app.schemas.metrics import BodyMetricCreate, HabitCreate, PlanGenerateRequest
from app.schemas.profile import NutritionProfilePatch
from app.services import (
    dashboard_service,
    exercises_service,
    llm_service,
    meals_service,
    meters_service,
    metrics_service,
    storage_service,
)

router = APIRouter(tags=["mcp"])
_bearer = HTTPBearer(auto_error=False)


def _tool_defs() -> list[dict[str, Any]]:
    """The tools agents can call, with their JSON input schemas."""
    return [
        {
            "name": "get_profile",
            "description": "Read current user's nutrition profile, calorie/macro targets, diet_type, allergies, and current weight.",
            "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
        },
        {
            "name": "update_profile",
            "description": "Partially update nutrition goals, dietary constraints, allergies, or daily targets.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "age": {"type": "integer"},
                    "sex": {"type": "string", "enum": ["male", "female", "other", "unspecified"]},
                    "height_cm": {"type": "number"},
                    "current_weight_kg": {"type": "number"},
                    "target_weight_kg": {"type": "number"},
                    "goal_type": {"type": "string", "enum": ["weight_gain", "maintenance", "fat_loss"]},
                    "activity_level": {"type": "string", "enum": ["sedentary", "light", "moderate", "active", "athlete"]},
                    "diet_type": {"type": "string"},
                    "allergies": {"type": "array", "items": {"type": "string"}},
                    "daily_calorie_target_kcal": {"type": "number"},
                    "daily_protein_target_g": {"type": "number"},
                    "daily_carbs_target_g": {"type": "number"},
                    "daily_fat_target_g": {"type": "number"},
                    "daily_fiber_target_g": {"type": "number"},
                    "clinical_notes": {"type": "string"},
                },
                "additionalProperties": False,
            },
        },
        {
            "name": "log_meal_structured",
            "description": "Log an itemized structured meal with agent-estimated macros (zero server LLM cost).",
            "inputSchema": {
                "type": "object",
                "required": ["items"],
                "properties": {
                    "eaten_at": {"type": "string"},
                    "meal_category": {"type": "string", "enum": ["breakfast", "lunch", "dinner", "snack", "other"]},
                    "external_id": {"type": "string"},
                    "note": {"type": "string"},
                    "items": {
                        "type": "array",
                        "minItems": 1,
                        "items": {
                            "type": "object",
                            "required": ["cleaned_food_name", "calories_kcal"],
                            "properties": {
                                "cleaned_food_name": {"type": "string"},
                                "portion_text": {"type": "string"},
                                "estimated_grams": {"type": "number"},
                                "catalog_food_id": {"type": "integer"},
                                "calories_kcal": {"type": "number"},
                                "protein_g": {"type": "number"},
                                "carbs_g": {"type": "number"},
                                "fat_g": {"type": "number"},
                                "fiber_g": {"type": "number"},
                                "micronutrients": {"type": "object"},
                                "coaching_note": {"type": "string"},
                            },
                            "additionalProperties": False,
                        },
                    },
                },
                "additionalProperties": False,
            },
        },
        {
            "name": "log_meal_nutrients",
            "description": "Log exact calories, macros, and micronutrients directly without item breakdown.",
            "inputSchema": {
                "type": "object",
                "required": ["calories_kcal"],
                "properties": {
                    "eaten_at": {"type": "string"},
                    "meal_category": {"type": "string", "enum": ["breakfast", "lunch", "dinner", "snack", "other"]},
                    "external_id": {"type": "string"},
                    "label": {"type": "string"},
                    "calories_kcal": {"type": "number"},
                    "protein_g": {"type": "number"},
                    "carbs_g": {"type": "number"},
                    "fat_g": {"type": "number"},
                    "fiber_g": {"type": "number"},
                    "micronutrients": {"type": "object"},
                },
                "additionalProperties": False,
            },
        },
        {
            "name": "update_meal_item",
            "description": "Update portion or macros on a logged meal item.",
            "inputSchema": {
                "type": "object",
                "required": ["meal_id", "item_id"],
                "properties": {
                    "meal_id": {"type": "integer"},
                    "item_id": {"type": "integer"},
                    "cleaned_food_name": {"type": "string"},
                    "portion_text": {"type": "string"},
                    "estimated_grams": {"type": "number"},
                    "calories_kcal": {"type": "number"},
                    "protein_g": {"type": "number"},
                    "carbs_g": {"type": "number"},
                    "fat_g": {"type": "number"},
                    "fiber_g": {"type": "number"},
                    "micronutrients": {"type": "object"},
                    "coaching_note": {"type": "string"},
                },
                "additionalProperties": False,
            },
        },
        {
            "name": "list_meals",
            "description": "List meals by date range, category, or search term.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "from": {"type": "string"},
                    "to": {"type": "string"},
                    "meal_category": {"type": "string"},
                    "entry_source": {"type": "string"},
                    "q": {"type": "string"},
                    "sort": {"type": "string", "enum": ["asc", "desc"]},
                    "limit": {"type": "integer"},
                    "offset": {"type": "integer"},
                },
                "additionalProperties": False,
            },
        },
        {
            "name": "log_exercise",
            "description": "Log a structured exercise session and agent-estimated calories burned.",
            "inputSchema": {
                "type": "object",
                "required": ["activity_name", "calories_burned_kcal"],
                "properties": {
                    "performed_at": {"type": "string"},
                    "activity_type": {
                        "type": "string",
                        "enum": ["cardio", "strength", "mobility", "sport", "daily_activity", "other"],
                    },
                    "activity_name": {"type": "string"},
                    "duration_minutes": {"type": "number"},
                    "distance_km": {"type": "number"},
                    "calories_burned_kcal": {"type": "number"},
                    "external_id": {"type": "string"},
                    "notes": {"type": "string"},
                },
                "additionalProperties": False,
            },
        },
        {
            "name": "list_exercises",
            "description": "List exercise outflow logs by date range, activity_type, or query.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "from": {"type": "string"},
                    "to": {"type": "string"},
                    "activity_type": {"type": "string"},
                    "entry_source": {"type": "string"},
                    "q": {"type": "string"},
                    "sort": {"type": "string", "enum": ["asc", "desc"]},
                    "limit": {"type": "integer"},
                    "offset": {"type": "integer"},
                },
                "additionalProperties": False,
            },
        },
        {
            "name": "log_body_metric",
            "description": "Record weight_kg and optional body fat/waist measurements.",
            "inputSchema": {
                "type": "object",
                "required": ["weight_kg"],
                "properties": {
                    "weight_kg": {"type": "number"},
                    "body_fat_pct": {"type": "number"},
                    "waist_cm": {"type": "number"},
                    "recorded_at": {"type": "string"},
                    "notes": {"type": "string"},
                    "sync_profile_weight": {"type": "boolean"},
                },
                "additionalProperties": False,
            },
        },
        {
            "name": "list_body_metrics",
            "description": "Read body weight and measurement time series.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "from": {"type": "string"},
                    "to": {"type": "string"},
                    "sort": {"type": "string", "enum": ["asc", "desc"]},
                    "limit": {"type": "integer"},
                    "offset": {"type": "integer"},
                },
                "additionalProperties": False,
            },
        },
        {
            "name": "log_habit",
            "description": "Log a habit check-in such as water_ml, sleep_hours, or steps.",
            "inputSchema": {
                "type": "object",
                "required": ["habit_key", "value"],
                "properties": {
                    "habit_key": {"type": "string"},
                    "value": {"type": "number"},
                    "unit": {"type": "string"},
                    "logged_at": {"type": "string"},
                    "notes": {"type": "string"},
                },
                "additionalProperties": False,
            },
        },
        {
            "name": "list_habits",
            "description": "Read habit check-in history.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "habit_key": {"type": "string"},
                    "from": {"type": "string"},
                    "to": {"type": "string"},
                    "sort": {"type": "string", "enum": ["asc", "desc"]},
                    "limit": {"type": "integer"},
                    "offset": {"type": "integer"},
                },
                "additionalProperties": False,
            },
        },
        {
            "name": "get_daily_summary",
            "description": "Read intake, exercise outflow, net calories, targets, and remaining targets for a local date.",
            "inputSchema": {
                "type": "object",
                "properties": {"date": {"type": "string"}},
                "additionalProperties": False,
            },
        },
        {
            "name": "get_dashboard",
            "description": "Read day/week/month intake, outflow, net calories, breakdowns, and weight trends.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "start_date": {"type": "string"},
                    "end_date": {"type": "string"},
                    "month": {"type": "string"},
                    "year": {"type": "string"},
                    "granularity": {"type": "string", "enum": ["day", "week", "month"]},
                    "include": {"type": "string"},
                },
                "additionalProperties": False,
            },
        },
        {
            "name": "get_server_recommendations",
            "description": "Premium only: generate daily personalized diet & exercise recommendations using server AI.",
            "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
        },
        {
            "name": "generate_meal_plan",
            "description": "Premium only: generate a multi-day meal plan using server AI.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "days": {"type": "integer"},
                    "focus": {"type": "string"},
                },
                "additionalProperties": False,
            },
        },
        {
            "name": "generate_health_plan",
            "description": "Premium only: generate a combined diet and exercise plan using server AI.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "days": {"type": "integer"},
                    "focus": {"type": "string"},
                },
                "additionalProperties": False,
            },
        },
    ]


def _parse_dt(val: str | None) -> datetime | None:
    """Parse an ISO datetime argument (or None)."""
    if not val:
        return None
    return datetime.fromisoformat(val.replace("Z", "+00:00"))


async def _dispatch_tool(
    name: str,
    args: dict[str, Any],
    platform_db: Session,
    ctx: Any,
) -> dict[str, Any]:
    """Run one tool call against the services and return its result. Counts MCP usage against the plan."""
    if "user_id" in args:
        raise VhealthError(
            422,
            "invalid_arguments",
            "user_id cannot be supplied to MCP tools; identity is bound to your Bearer token",
        )

    user = ctx.user
    src = {"source_app_id": ctx.app_id, "source_org_id": ctx.org_id}
    with storage_service.open_domain_session(platform_db, user.id, ctx.org_id) as (domain_db, storage_mode):
        if name == "get_profile":
            return meals_service.profile_to_out(
                meals_service.get_or_create_profile(domain_db, user.id)
            ).model_dump(mode="json")

        if name == "update_profile":
            payload = NutritionProfilePatch.model_validate(args)
            return meals_service.update_profile(domain_db, user.id, payload).model_dump(mode="json")

        if name == "log_meal_structured":
            payload = MealStructuredCreate.model_validate(args)
            return meals_service.create_structured_meal(
                platform_db, domain_db, user, storage_mode, payload, client_channel="mcp", **src,
            ).model_dump(mode="json")

        if name == "log_meal_nutrients":
            payload = MealNutrientsCreate.model_validate(args)
            return meals_service.create_nutrients_only_meal(
                platform_db, domain_db, user, storage_mode, payload, client_channel="mcp", **src,
            ).model_dump(mode="json")

        if name == "update_meal_item":
            args_copy = dict(args)
            meal_id = int(args_copy.pop("meal_id"))
            item_id = int(args_copy.pop("item_id"))
            payload = MealItemPatch.model_validate(args_copy)
            return meals_service.patch_meal_item(
                domain_db, user.id, meal_id, item_id, payload
            ).model_dump(mode="json")

        if name == "list_meals":
            items, total = meals_service.list_meals(
                domain_db,
                user.id,
                from_dt=_parse_dt(args.get("from")),
                to_dt=_parse_dt(args.get("to")),
                meal_category=args.get("meal_category"),
                entry_source=args.get("entry_source"),
                q=args.get("q"),
                sort=args.get("sort", "desc"),
                limit=min(100, max(1, int(args.get("limit", 20)))),
                offset=max(0, int(args.get("offset", 0))),
            )
            return {"items": [i.model_dump(mode="json") for i in items], "total": total}

        if name == "log_exercise":
            payload = ExerciseCreate.model_validate(args)
            return exercises_service.create_structured_exercise(
                platform_db, domain_db, user, storage_mode, payload, client_channel="mcp", **src,
            ).model_dump(mode="json")

        if name == "list_exercises":
            items, total = exercises_service.list_exercises(
                domain_db,
                user.id,
                from_dt=_parse_dt(args.get("from")),
                to_dt=_parse_dt(args.get("to")),
                activity_type=args.get("activity_type"),
                entry_source=args.get("entry_source"),
                q=args.get("q"),
                sort=args.get("sort", "desc"),
                limit=min(100, max(1, int(args.get("limit", 20)))),
                offset=max(0, int(args.get("offset", 0))),
            )
            return {"items": [i.model_dump(mode="json") for i in items], "total": total}

        if name == "log_body_metric":
            payload = BodyMetricCreate.model_validate(args)
            return metrics_service.create_body_metric(domain_db, user.id, payload, **src).model_dump(mode="json")

        if name == "list_body_metrics":
            items, total = metrics_service.list_body_metrics(
                domain_db,
                user.id,
                from_dt=_parse_dt(args.get("from")),
                to_dt=_parse_dt(args.get("to")),
                sort=args.get("sort", "desc"),
                limit=min(100, max(1, int(args.get("limit", 20)))),
                offset=max(0, int(args.get("offset", 0))),
            )
            return {"items": [i.model_dump(mode="json") for i in items], "total": total}

        if name == "log_habit":
            payload = HabitCreate.model_validate(args)
            return metrics_service.create_habit(domain_db, user.id, payload, **src).model_dump(mode="json")

        if name == "list_habits":
            items, total = metrics_service.list_habits(
                domain_db,
                user.id,
                habit_key=args.get("habit_key"),
                from_dt=_parse_dt(args.get("from")),
                to_dt=_parse_dt(args.get("to")),
                sort=args.get("sort", "desc"),
                limit=min(100, max(1, int(args.get("limit", 20)))),
                offset=max(0, int(args.get("offset", 0))),
            )
            return {"items": [i.model_dump(mode="json") for i in items], "total": total}

        if name == "get_daily_summary":
            return meals_service.compute_daily_summary(
                domain_db, user, args.get("date")
            ).model_dump(mode="json")

        if name == "get_dashboard":
            return dashboard_service.build_dashboard(
                domain_db,
                user,
                start_date=args.get("start_date"),
                end_date=args.get("end_date"),
                month=args.get("month"),
                year=args.get("year"),
                granularity=args.get("granularity"),
                include=args.get("include"),
            ).model_dump(mode="json")

        if name == "get_server_recommendations":
            return await llm_service.generate_daily_recommendations(
                platform_db, domain_db, user, source_org_id=ctx.org_id
            )

        if name == "generate_meal_plan":
            req = PlanGenerateRequest.model_validate(args)
            return await llm_service.generate_plan(
                platform_db, domain_db, user, kind="meals", days=req.days, focus=req.focus,
                source_org_id=ctx.org_id,
            )

        if name == "generate_health_plan":
            req = PlanGenerateRequest.model_validate(args)
            return await llm_service.generate_plan(
                platform_db, domain_db, user, kind="health", days=req.days, focus=req.focus,
                source_org_id=ctx.org_id,
            )

    raise VhealthError(404, "unknown_tool", f"Unknown MCP tool '{name}'")


def _auth_mcp(
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
    platform_db: Session = Depends(get_platform_db),
):
    """Authenticate an MCP request with a bearer token (scopes checked per tool)."""
    if credentials is None or credentials.scheme.lower() != "bearer" or not credentials.credentials:
        raise VhealthError(401, "unauthorized", "Authentication credentials required for /mcp")
    ctx = authenticate_bearer(credentials.credentials, platform_db)
    enforce_scope(ctx, "mcp")
    record_app_traffic(platform_db, ctx, "mcp_call")
    return ctx


@router.get("/mcp")
def mcp_info(ctx=Depends(_auth_mcp)) -> dict[str, Any]:
    """Describe the MCP server for clients that GET it."""
    return {
        "server": "vhealth-mcp",
        "transport": "streamable-http",
        "protocolVersion": "2025-03-26",
        "user_id": ctx.user.id,
        "plan_tier": ctx.user.plan_tier,
        "tools_count": len(_tool_defs()),
    }


@router.post("/mcp")
async def mcp_rpc(
    request: Request,
    ctx=Depends(_auth_mcp),
    platform_db: Session = Depends(get_platform_db),
):
    """Handle a JSON-RPC request (initialize, tools/list, tools/call) and return a JSON-RPC response."""
    settings = get_settings()
    ip = get_client_ip(request)
    rate_limiter.check(f"mcp:u:{ctx.user.id}", settings.rl_mcp_limit, settings.rl_mcp_window_seconds)
    rate_limiter.check(f"mcp:ip:{ip}", settings.rl_mcp_limit, settings.rl_mcp_window_seconds)

    try:
        rpc = await request.json()
    except Exception:
        return JSONResponse(
            status_code=400,
            content={"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}},
        )

    rpc_id = rpc.get("id")
    method = rpc.get("method")
    params = rpc.get("params") or {}

    if method == "notifications/initialized":
        return Response(status_code=status.HTTP_202_ACCEPTED)

    if method == "ping":
        return {"jsonrpc": "2.0", "id": rpc_id, "result": {}}

    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": rpc_id,
            "result": {
                "protocolVersion": "2025-03-26",
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": "vhealth-mcp", "version": "0.1.0"},
            },
        }

    if method == "tools/list":
        return {
            "jsonrpc": "2.0",
            "id": rpc_id,
            "result": {"tools": _tool_defs()},
        }

    if method == "tools/call":
        meters_service.check_and_increment_mcp_call(platform_db, ctx.user)
        tool_name = params.get("name")
        arguments = params.get("arguments") or {}
        if not isinstance(arguments, dict):
            return {
                "jsonrpc": "2.0",
                "id": rpc_id,
                "result": {
                    "isError": True,
                    "content": [{"type": "text", "text": json.dumps({"error": {"code": "invalid_arguments", "message": "arguments must be an object"}})}],
                },
            }
        try:
            res = await _dispatch_tool(tool_name, arguments, platform_db, ctx)
            return {
                "jsonrpc": "2.0",
                "id": rpc_id,
                "result": {
                    "isError": False,
                    "content": [{"type": "text", "text": json.dumps(res)}],
                    "structuredContent": res,
                },
            }
        except VhealthError as exc:
            err_body = {"error": {"code": exc.code, "message": exc.message, "details": exc.details}}
            return {
                "jsonrpc": "2.0",
                "id": rpc_id,
                "result": {
                    "isError": True,
                    "content": [{"type": "text", "text": json.dumps(err_body)}],
                    "structuredContent": err_body,
                },
            }
        except (ValidationError, ValueError, TypeError) as exc:
            err_body = {"error": {"code": "validation_error", "message": str(exc)}}
            return {
                "jsonrpc": "2.0",
                "id": rpc_id,
                "result": {
                    "isError": True,
                    "content": [{"type": "text", "text": json.dumps(err_body)}],
                    "structuredContent": err_body,
                },
            }

    return JSONResponse(
        status_code=200,
        content={
            "jsonrpc": "2.0",
            "id": rpc_id,
            "error": {"code": -32601, "message": f"Method not found: {method}"},
        },
    )
