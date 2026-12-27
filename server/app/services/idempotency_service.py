"""Idempotency-Key support: a retried write with the same key and body returns the first response instead of writing twice."""
from __future__ import annotations

import hashlib
import json
from typing import Any

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.errors import VhealthError
from app.models.platform import IdempotencyRecord


def hash_request_payload(payload: Any) -> str:
    """A stable hash of a request body, to spot the same key reused with a different body."""
    serialized = json.dumps(payload, sort_keys=True, default=str)
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


def lookup_idempotency(
    platform_db: Session,
    user_id: int,
    method: str,
    path: str,
    idempotency_key: str | None,
    req_hash: str,
) -> tuple[int, dict[str, Any]] | None:
    """The stored (status, response) for this user, route and key, or None. Raises VhealthError(409) if the body differs."""
    if not idempotency_key:
        return None
    record = (
        platform_db.query(IdempotencyRecord)
        .filter(
            IdempotencyRecord.user_id == user_id,
            IdempotencyRecord.method == method,
            IdempotencyRecord.path == path,
            IdempotencyRecord.idempotency_key == idempotency_key,
        )
        .first()
    )
    if record is None:
        return None
    if record.request_hash != req_hash:
        raise VhealthError(
            409,
            "idempotency_conflict",
            "Idempotency-Key was already used with a different request payload",
        )
    return record.status_code, record.response_json


def store_idempotency(
    platform_db: Session,
    user_id: int,
    method: str,
    path: str,
    idempotency_key: str | None,
    req_hash: str,
    status_code: int,
    response_json: dict[str, Any],
) -> None:
    """Remember the response for this user, route and key."""
    if not idempotency_key:
        return
    record = IdempotencyRecord(
        user_id=user_id,
        method=method,
        path=path,
        idempotency_key=idempotency_key,
        request_hash=req_hash,
        status_code=status_code,
        response_json=response_json,
    )
    platform_db.add(record)
    try:
        platform_db.commit()
    except IntegrityError:
        platform_db.rollback()
