"""Premium API: server-AI recommendations and plans, unified free-text logging, the food catalog and verifying AI estimates."""
from __future__ import annotations

import csv
import io
import json
from typing import Any, Literal

from fastapi import APIRouter, Depends, Query, Response, status
from sqlalchemy.orm import Session, selectinload

from app.api.deps import (
    AuthContext,
    get_current_admin,
    get_domain_db,
    get_platform_db,
    require_scope,
)
from app.core.errors import VhealthError
from app.core.security import utcnow
from app.models.domain import ExerciseLog, FoodNutritionCatalog, MealItem, MealLog
from app.models.platform import User
from app.schemas.exercises import ExerciseLogTextCreate, ExerciseOut
from app.schemas.meals import MealItemOut, MealLogTextCreate
from app.schemas.metrics import (
    CatalogFoodCreate,
    CatalogFoodOut,
    CatalogFoodPatch,
    PaginatedResponse,
    PlanGenerateRequest,
    UnifiedLogTextRequest,
    VerifyExerciseRequest,
    VerifyMealItemRequest,
)
from app.services import exercises_service, llm_service, meals_service

router = APIRouter(tags=["premium-and-catalog"])


def _catalog_to_out(row: FoodNutritionCatalog) -> CatalogFoodOut:
    """A catalog food as the API returns it."""
    return CatalogFoodOut(
        id=row.id,
        canonical_name=row.canonical_name,
        aliases=list(row.aliases_json or []),
        default_serving_unit=row.default_serving_unit,
        default_serving_grams=row.default_serving_grams,
        calories_per_100g=row.calories_per_100g,
        protein_per_100g=row.protein_per_100g,
        carbs_per_100g=row.carbs_per_100g,
        fat_per_100g=row.fat_per_100g,
        fiber_per_100g=row.fiber_per_100g,
        micronutrients=dict(row.micronutrients_json or {}),
        verification_status=row.verification_status,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


@router.get("/recommendations/daily")
async def get_daily_recommendations(
    ctx: AuthContext = Depends(require_scope("meals:read")),
    platform_db: Session = Depends(get_platform_db),
    domain_pair: tuple[Session, str] = Depends(get_domain_db),
) -> dict[str, Any]:
    """AI suggestions for the rest of today (Premium)."""
    domain_db, _ = domain_pair
    return await llm_service.generate_daily_recommendations(
        platform_db, domain_db, ctx.user, source_org_id=ctx.org_id
    )


@router.post("/plans/meals/generate")
async def generate_meal_plan(
    payload: PlanGenerateRequest = PlanGenerateRequest(),
    ctx: AuthContext = Depends(require_scope("meals:read")),
    platform_db: Session = Depends(get_platform_db),
    domain_pair: tuple[Session, str] = Depends(get_domain_db),
) -> dict[str, Any]:
    """An AI meal plan for N days (Premium)."""
    domain_db, _ = domain_pair
    return await llm_service.generate_plan(
        platform_db, domain_db, ctx.user, kind="meals", days=payload.days, focus=payload.focus,
        source_org_id=ctx.org_id,
    )


@router.post("/plans/health/generate")
async def generate_health_plan(
    payload: PlanGenerateRequest = PlanGenerateRequest(),
    ctx: AuthContext = Depends(require_scope("meals:read")),
    platform_db: Session = Depends(get_platform_db),
    domain_pair: tuple[Session, str] = Depends(get_domain_db),
) -> dict[str, Any]:
    """An AI meal-and-exercise plan for N days (Premium)."""
    domain_db, _ = domain_pair
    return await llm_service.generate_plan(
        platform_db, domain_db, ctx.user, kind="health", days=payload.days, focus=payload.focus,
        source_org_id=ctx.org_id,
    )


@router.post("/log-text", status_code=status.HTTP_201_CREATED)
async def unified_log_text(
    payload: UnifiedLogTextRequest,
    ctx: AuthContext = Depends(require_scope("meals:write")),
    platform_db: Session = Depends(get_platform_db),
    domain_pair: tuple[Session, str] = Depends(get_domain_db),
):
    """Log free text that may be a meal or a workout; the server works out which (Premium)."""
    domain_db, storage_mode = domain_pair
    lower = payload.text.lower()
    if any(w in lower for w in ("ran", "run", "walk", "cycle", "gym", "workout", "swim", "yoga")):
        ex = await llm_service.parse_exercise_log_text(
            platform_db,
            domain_db,
            ctx.user,
            storage_mode,
            ExerciseLogTextCreate(text=payload.text, performed_at=payload.occurred_at),
            source_app_id=ctx.app_id, source_org_id=ctx.org_id,
        )
        return {"kind": "exercise", "exercise": ex}
    res = await llm_service.parse_meal_log_text(
        platform_db,
        domain_db,
        ctx.user,
        storage_mode,
        MealLogTextCreate(text=payload.text, eaten_at=payload.occurred_at),
        source_app_id=ctx.app_id, source_org_id=ctx.org_id,
    )
    return {"kind": "meal", **res.model_dump(mode="json")}


@router.get("/catalog/foods", response_model=PaginatedResponse[CatalogFoodOut])
def search_catalog_foods(
    q: str | None = Query(default=None),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    _ctx: AuthContext = Depends(require_scope("meals:read")),
    platform_db: Session = Depends(get_platform_db),
) -> PaginatedResponse[CatalogFoodOut]:
    """Search the food catalog by name or alias."""
    query = platform_db.query(FoodNutritionCatalog)
    if q:
        pat = f"%{q.strip().lower()}%"
        rows = query.order_by(FoodNutritionCatalog.canonical_name.asc()).all()
        filtered = [
            r
            for r in rows
            if pat.strip("%") in r.canonical_name.lower()
            or any(pat.strip("%") in a.lower() for a in (r.aliases_json or []))
        ]
        total = len(filtered)
        page = filtered[offset : offset + limit]
        return PaginatedResponse(
            items=[_catalog_to_out(r) for r in page], total=total, limit=limit, offset=offset
        )
    total = query.count()
    rows = query.order_by(FoodNutritionCatalog.canonical_name.asc()).limit(limit).offset(offset).all()
    return PaginatedResponse(items=[_catalog_to_out(r) for r in rows], total=total, limit=limit, offset=offset)


@router.post("/catalog/foods", response_model=CatalogFoodOut, status_code=status.HTTP_201_CREATED)
def create_catalog_food(
    payload: CatalogFoodCreate,
    _admin: User = Depends(get_current_admin),
    platform_db: Session = Depends(get_platform_db),
) -> CatalogFoodOut:
    """Add a food to the catalog (platform admin)."""
    name_norm = payload.canonical_name.strip().lower()
    if platform_db.query(FoodNutritionCatalog).filter(FoodNutritionCatalog.canonical_name == name_norm).first():
        raise VhealthError(409, "duplicate_food", "Catalog food already exists")
    row = FoodNutritionCatalog(
        canonical_name=name_norm,
        aliases_json=payload.aliases,
        default_serving_unit=payload.default_serving_unit,
        default_serving_grams=payload.default_serving_grams,
        calories_per_100g=payload.calories_per_100g,
        protein_per_100g=payload.protein_per_100g,
        carbs_per_100g=payload.carbs_per_100g,
        fat_per_100g=payload.fat_per_100g,
        fiber_per_100g=payload.fiber_per_100g,
        micronutrients_json=payload.micronutrients,
        verification_status=payload.verification_status,
    )
    platform_db.add(row)
    platform_db.commit()
    platform_db.refresh(row)
    return _catalog_to_out(row)


@router.patch("/catalog/foods/{food_id}", response_model=CatalogFoodOut)
def patch_catalog_food(
    food_id: int,
    payload: CatalogFoodPatch,
    _admin: User = Depends(get_current_admin),
    platform_db: Session = Depends(get_platform_db),
) -> CatalogFoodOut:
    """Edit or verify a catalog food (platform admin)."""
    row = platform_db.query(FoodNutritionCatalog).filter(FoodNutritionCatalog.id == food_id).first()
    if row is None:
        raise VhealthError(404, "not_found", "Catalog food not found")
    data = payload.model_dump(exclude_unset=True)
    if "aliases" in data:
        row.aliases_json = list(data.pop("aliases") or [])
    if "micronutrients" in data:
        row.micronutrients_json = dict(data.pop("micronutrients") or {})
    for k, v in data.items():
        setattr(row, k, v)
    platform_db.commit()
    platform_db.refresh(row)
    return _catalog_to_out(row)


@router.post("/meals/items/{item_id}/verify", response_model=MealItemOut)
def verify_meal_item(
    item_id: int,
    payload: VerifyMealItemRequest,
    admin: User = Depends(get_current_admin),
    platform_db: Session = Depends(get_platform_db),
) -> MealItemOut:
    """Confirm or correct an AI-estimated meal item; optionally add it to the catalog."""
    item = platform_db.query(MealItem).filter(MealItem.id == item_id).first()
    if item is None:
        raise VhealthError(404, "not_found", "Meal item not found")
    item.verified_calories_kcal = payload.calories_kcal
    item.verified_protein_g = payload.protein_g
    item.verified_carbs_g = payload.carbs_g
    item.verified_fat_g = payload.fat_g
    item.verified_fiber_g = payload.fiber_g
    item.is_verified = True
    item.verified_by_user_id = admin.id
    item.verified_at = utcnow()
    if item.meal_log is not None:
        item.meal_log.parse_status = "verified"

    if payload.promote_to_catalog and item.estimated_grams and item.estimated_grams > 0:
        factor = 100.0 / item.estimated_grams
        canon = item.cleaned_food_name.strip().lower()
        cat = platform_db.query(FoodNutritionCatalog).filter(FoodNutritionCatalog.canonical_name == canon).first()
        if cat is None:
            cat = FoodNutritionCatalog(
                canonical_name=canon,
                aliases_json=[],
                calories_per_100g=round(payload.calories_kcal * factor, 2),
                protein_per_100g=round(payload.protein_g * factor, 2),
                carbs_per_100g=round(payload.carbs_g * factor, 2),
                fat_per_100g=round(payload.fat_g * factor, 2),
                fiber_per_100g=round(payload.fiber_g * factor, 2),
                micronutrients_json=dict(item.micronutrients_json or {}),
                verification_status="human_verified",
            )
            platform_db.add(cat)
            platform_db.flush()
        else:
            cat.calories_per_100g = round(payload.calories_kcal * factor, 2)
            cat.protein_per_100g = round(payload.protein_g * factor, 2)
            cat.carbs_per_100g = round(payload.carbs_g * factor, 2)
            cat.fat_per_100g = round(payload.fat_g * factor, 2)
            cat.fiber_per_100g = round(payload.fiber_g * factor, 2)
            cat.verification_status = "human_verified"
        item.catalog_food_id = cat.id

    platform_db.commit()
    platform_db.refresh(item)
    return meals_service.meal_item_to_out(item)


@router.post("/exercises/{exercise_id}/verify", response_model=ExerciseOut)
def verify_exercise(
    exercise_id: int,
    payload: VerifyExerciseRequest,
    admin: User = Depends(get_current_admin),
    platform_db: Session = Depends(get_platform_db),
) -> ExerciseOut:
    """Confirm or correct an AI-estimated calories-burned value."""
    ex = platform_db.query(ExerciseLog).filter(ExerciseLog.id == exercise_id).first()
    if ex is None:
        raise VhealthError(404, "not_found", "Exercise log not found")
    ex.verified_calories_burned_kcal = payload.calories_burned_kcal
    ex.is_verified = True
    ex.verified_by_user_id = admin.id
    ex.verified_at = utcnow()
    ex.parse_status = "verified"
    platform_db.commit()
    platform_db.refresh(ex)
    return exercises_service.exercise_to_out(ex)


@router.get("/admin/exports/verified-meals")
def export_verified_meals(
    format: Literal["jsonl", "csv"] = Query(default="jsonl"),
    _admin: User = Depends(get_current_admin),
    platform_db: Session = Depends(get_platform_db),
) -> Response:
    """Export PII-stripped training rows filtered strictly to entry_source='llm' AND client_channel='api' AND is_verified=true."""
    meals = (
        platform_db.query(MealLog)
        .options(selectinload(MealLog.items))
        .filter(
            MealLog.entry_source == "llm",
            MealLog.client_channel == "api",
            MealLog.items.any(MealItem.is_verified.is_(True)),
        )
        .order_by(MealLog.id.asc())
        .all()
    )

    records = []
    for m in meals:
        verified_items = [
            {
                "cleaned_food_name": i.cleaned_food_name,
                "portion_text": i.portion_text,
                "estimated_grams": i.estimated_grams,
                "calories_kcal": i.verified_calories_kcal,
                "protein_g": i.verified_protein_g,
                "carbs_g": i.verified_carbs_g,
                "fat_g": i.verified_fat_g,
                "fiber_g": i.verified_fiber_g,
                "micronutrients": i.micronutrients_json,
            }
            for i in m.items
            if i.is_verified
        ]
        if verified_items:
            records.append(
                {
                    "meal_log_id": m.id,
                    "raw_input_text": m.raw_input_text,
                    "meal_category": m.meal_category,
                    "llm_provider": m.llm_provider,
                    "llm_model": m.llm_model,
                    "verified_items": verified_items,
                }
            )

    if format == "jsonl":
        body = "\n".join(json.dumps(r) for r in records) + ("\n" if records else "")
        return Response(content=body, media_type="application/x-ndjson")

    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["meal_log_id", "raw_input_text", "meal_category", "verified_items_json"])
    for r in records:
        writer.writerow([r["meal_log_id"], r["raw_input_text"], r["meal_category"], json.dumps(r["verified_items"])])
    return Response(content=buf.getvalue(), media_type="text/csv; charset=utf-8")
