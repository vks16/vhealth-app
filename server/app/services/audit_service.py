"""The audit log: who did what to what. Never put emails or secrets in ``before``/``after``."""
from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from app.models.system import AuditLog


def record(
    platform_db: Session,
    actor_type: str,
    actor_id: int | None,
    action: str,
    target_type: str | None = None,
    target_id: int | None = None,
    org_id: int | None = None,
    before: dict[str, Any] | None = None,
    after: dict[str, Any] | None = None,
    ip: str | None = None,
    user_agent: str | None = None,
    request_id: str | None = None,
) -> AuditLog:
    """Append an audit entry and commit.

    Args:
        actor_type: "user" or "system". action: snake_case verb, e.g. "order_approved".
        target_type/target_id: what was acted on. before/after: small dicts of ids, roles, codes.
    """
    entry = AuditLog(
        actor_type=actor_type,
        actor_id=actor_id,
        org_id=org_id,
        action=action,
        target_type=target_type,
        target_id=target_id,
        before_json=before,
        after_json=after,
        ip=ip,
        user_agent=user_agent,
        request_id=request_id,
    )
    platform_db.add(entry)
    platform_db.commit()
    platform_db.refresh(entry)
    return entry