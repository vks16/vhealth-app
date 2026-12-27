"""REST API v1 routers, one module per area, all mounted under /api/v1 in main.py."""
from fastapi import APIRouter

from app.api.v1 import (
    account,
    admin_ops,
    auth,
    billing,
    billing_webhooks,
    body_metrics,
    dashboard,
    developer,
    developer_billing,
    exercises,
    habits,
    identity,
    maintenance,
    meals,
    oauth,
    platform,
    platform_billing,
    platform_orgs,
    platform_support,
    platform_system,
    platform_users,
    premium,
    profile,
    public_pricing,
    settings,
    support,
    usage,
)

api_v1_router = APIRouter()
api_v1_router.include_router(auth.router)
api_v1_router.include_router(billing.router)
api_v1_router.include_router(billing_webhooks.router)
api_v1_router.include_router(identity.router)
api_v1_router.include_router(developer.router)
api_v1_router.include_router(developer_billing.router)
api_v1_router.include_router(admin_ops.router)
api_v1_router.include_router(profile.router)
api_v1_router.include_router(settings.router)
api_v1_router.include_router(meals.router)
api_v1_router.include_router(oauth.router)
api_v1_router.include_router(platform.router)
api_v1_router.include_router(platform_billing.router)
api_v1_router.include_router(platform_orgs.router)
api_v1_router.include_router(platform_support.router)
api_v1_router.include_router(platform_system.router)
api_v1_router.include_router(platform_users.router)
api_v1_router.include_router(public_pricing.router)
api_v1_router.include_router(maintenance.router)
api_v1_router.include_router(exercises.router)
api_v1_router.include_router(body_metrics.router)
api_v1_router.include_router(habits.router)
api_v1_router.include_router(dashboard.router)
api_v1_router.include_router(usage.router)
api_v1_router.include_router(account.router)
api_v1_router.include_router(premium.router)
api_v1_router.include_router(support.router)
