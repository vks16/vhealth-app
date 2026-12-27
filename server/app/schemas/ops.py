"""Responses for the operator stats endpoints (/admin/system-stats, /ops/run)."""
from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel


class OpsRecommendationOut(BaseModel):
    """A suggested action from the threshold checks (e.g. raise the DB pool)."""
    code: str
    severity: Literal["ok", "warn", "upgrade"]
    component: Literal["fastapi", "postgres", "disk", "traffic"]
    message: str
    action: str


class TrafficStatsOut(BaseModel):
    """Request counts, error rate and latency percentiles since start and in the recent window."""
    uptime_seconds: float
    total_requests: int
    window_seconds: int
    window_requests: int
    window_rps: float
    counts_by_group: dict[str, int]
    status_buckets: dict[str, int]
    error_5xx_rate_pct: float
    p50_ms: float
    p95_ms: float
    p99_ms: float


class SystemStatsOut(BaseModel):
    """Overall health: traffic, DB pool, database, host and recommendations."""
    generated_at: str
    overall_status: Literal["ok", "warn", "upgrade"]
    traffic: TrafficStatsOut
    db_pool: dict[str, Any]
    database: dict[str, Any]
    host: dict[str, Any]
    recommendations: list[OpsRecommendationOut]


class OpsRunRequest(BaseModel):
    """Which ops tasks to run now (alerts, monthly report, backup)."""
    send_alerts: bool = True
    send_monthly_report: bool = False
    run_backup: bool = False
    force_alert: bool = False


class OpsRunResponse(BaseModel):
    """What each ops task did."""
    stats: SystemStatsOut
    alert_email: dict[str, Any] | None = None
    monthly_report_email: dict[str, Any] | None = None
    backup: dict[str, Any] | None = None
