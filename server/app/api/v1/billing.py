"""Personal plan checkout (/api/v1/billing/checkout) for users buying for themselves."""
from __future__ import annotations


from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.api.deps import get_auth_context, get_platform_db
from app.core.errors import VhealthError
from app.core.config import get_settings
from app.services import audit_service, checkout_service

router = APIRouter(prefix="/billing", tags=["billing"])


class CheckoutRequest(BaseModel):
    """Choose a personal plan and interval, optionally with a coupon."""
    plan_code: str
    interval: str = "month"
    coupon_code: str | None = None
    # Unused since orders; still checked when sent.
    success_url: str | None = None
    cancel_url: str | None = None


def _check_return_url(url: str) -> None:
    """Refuse return URLs that aren't on the console or account site."""
    allowed = tuple(b.rstrip("/") + "/" for b in (get_settings().console_base_url, get_settings().account_base_url))
    if not url.startswith(allowed):
        raise VhealthError(422, "invalid_return_url", "Return URLs must be on the console or account site")


@router.post("/checkout")
def personal_checkout(
    payload: CheckoutRequest,
    ctx=Depends(get_auth_context),
    platform_db: Session = Depends(get_platform_db),
):
    """Personal plans (owner_type=user). Same rules as org checkout: never a paid plan for free."""
    for url in (payload.success_url, payload.cancel_url):
        if url is not None:
            _check_return_url(url)
    result = checkout_service.start_checkout(
        platform_db, "user", ctx.user.id, "personal", None, ctx.user.full_name or ctx.user.email, ctx.user,
        payload.plan_code, payload.interval, coupon_code=payload.coupon_code or None,
    )
    audit_service.record(platform_db, "user", ctx.user.id, "subscription_checkout_started",
                         target_type="order" if result["order_id"] else "subscription",
                         target_id=result["order_id"] or result["subscription_id"],
                         after={k: result.get(k) for k in ("plan_code", "status", "coupon")})
    return result
