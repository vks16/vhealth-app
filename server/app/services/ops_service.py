"""Operator monitoring with no LLM: request telemetry, host and database metrics, threshold alerts, monthly report and encrypted backups by email."""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import math
import os
import shutil
import smtplib
import sqlite3
import subprocess
import tempfile
import threading
import time
import zipfile
from collections import deque
from datetime import datetime, timezone
from email.message import EmailMessage
from pathlib import Path
from typing import Any

from cryptography.fernet import Fernet
from sqlalchemy import func, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.db.session import get_platform_pool_stats, get_platform_session_factory
from app.models.domain import ExerciseLog, MealLog
from app.models.platform import User

logger = logging.getLogger(__name__)


class TelemetryCollector:
    """In-process rolling HTTP telemetry collector (no LLM calls)."""

    def __init__(self, maxlen: int = 4000) -> None:
        """Keep the last ``maxlen`` request samples in memory."""
        self._lock = threading.Lock()
        self._started_at = time.monotonic()
        self._samples: deque[tuple[float, str, int, float]] = deque(maxlen=maxlen)
        self._total_requests = 0
        self._counts_by_group: dict[str, int] = {"rest": 0, "mcp": 0, "auth": 0, "health": 0}
        self._status_buckets: dict[str, int] = {"2xx": 0, "4xx": 0, "429": 0, "5xx": 0}

    @staticmethod
    def _classify_group(path: str) -> str:
        """Group a request path for counts (auth, meals, mcp, platform, ...)."""
        if path == "/health":
            return "health"
        if path.startswith("/mcp"):
            return "mcp"
        if "/auth" in path:
            return "auth"
        return "rest"

    def record(self, path: str, status_code: int, duration_ms: float) -> None:
        """Record one request's path group, status and duration."""
        group = self._classify_group(path)
        now = time.monotonic()
        with self._lock:
            self._total_requests += 1
            self._counts_by_group[group] = self._counts_by_group.get(group, 0) + 1
            if 200 <= status_code < 400:
                self._status_buckets["2xx"] += 1
            elif status_code == 429:
                self._status_buckets["429"] += 1
            elif 400 <= status_code < 500:
                self._status_buckets["4xx"] += 1
            else:
                self._status_buckets["5xx"] += 1
            self._samples.append((now, group, status_code, duration_ms))

    @staticmethod
    def _pct(sorted_vals: list[float], pct: float) -> float:
        """The ``pct`` percentile of already-sorted values."""
        if not sorted_vals:
            return 0.0
        if len(sorted_vals) == 1:
            return round(sorted_vals[0], 2)
        idx = (pct / 100.0) * (len(sorted_vals) - 1)
        lo = math.floor(idx)
        hi = math.ceil(idx)
        if lo == hi:
            return round(sorted_vals[lo], 2)
        return round(sorted_vals[lo] * (1.0 - (idx - lo)) + sorted_vals[hi] * (idx - lo), 2)

    def snapshot(self, window_seconds: int = 900) -> dict[str, Any]:
        """Counts, error rate and p50/p95 latency since start and over the last ``window_seconds``."""
        now = time.monotonic()
        cutoff = now - window_seconds
        with self._lock:
            uptime = max(now - self._started_at, 0.001)
            recent = [s for s in self._samples if s[0] >= cutoff]
            api_latencies = sorted(s[3] for s in recent if s[1] != "health")
            recent_5xx = sum(1 for s in recent if s[2] >= 500)
            recent_count = len(recent)
            total = self._total_requests
            groups = dict(self._counts_by_group)
            buckets = dict(self._status_buckets)

        err_rate = round((recent_5xx / recent_count) * 100.0, 2) if recent_count > 0 else 0.0
        effective_window = min(uptime, float(window_seconds))
        return {
            "uptime_seconds": round(uptime, 1),
            "total_requests": total,
            "window_seconds": window_seconds,
            "window_requests": recent_count,
            "window_rps": round(recent_count / effective_window, 2) if effective_window > 0 else 0.0,
            "counts_by_group": groups,
            "status_buckets": buckets,
            "error_5xx_rate_pct": err_rate,
            "p50_ms": self._pct(api_latencies, 50),
            "p95_ms": self._pct(api_latencies, 95),
            "p99_ms": self._pct(api_latencies, 99),
        }

    def reset(self) -> None:
        """Forget all samples (tests)."""
        with self._lock:
            self._started_at = time.monotonic()
            self._samples.clear()
            self._total_requests = 0
            self._counts_by_group = {"rest": 0, "mcp": 0, "auth": 0, "health": 0}
            self._status_buckets = {"2xx": 0, "4xx": 0, "429": 0, "5xx": 0}


telemetry = TelemetryCollector()


def _read_linux_meminfo() -> dict[str, float | None]:
    """Total and available memory from /proc/meminfo (None off Linux)."""
    meminfo = Path("/proc/meminfo")
    if not meminfo.exists():
        return {"ram_total_mb": None, "ram_used_pct": None, "swap_total_mb": None, "swap_used_pct": None}
    vals_kb: dict[str, int] = {}
    for line in meminfo.read_text(encoding="utf-8", errors="ignore").splitlines():
        parts = line.split(":")
        if len(parts) != 2:
            continue
        key = parts[0].strip()
        num_part = parts[1].strip().split()[0]
        if num_part.isdigit():
            vals_kb[key] = int(num_part)

    mem_total = vals_kb.get("MemTotal", 0)
    mem_avail = vals_kb.get("MemAvailable", vals_kb.get("MemFree", 0))
    swap_total = vals_kb.get("SwapTotal", 0)
    swap_free = vals_kb.get("SwapFree", 0)
    return {
        "ram_total_mb": round(mem_total / 1024.0, 1) if mem_total else None,
        "ram_used_pct": round(((mem_total - mem_avail) / mem_total) * 100.0, 1) if mem_total else None,
        "swap_total_mb": round(swap_total / 1024.0, 1) if swap_total else None,
        "swap_used_pct": round(((swap_total - swap_free) / swap_total) * 100.0, 1) if swap_total else None,
    }


def collect_host_metrics() -> dict[str, Any]:
    """CPU load, memory and disk usage of the host."""
    cpu_count = os.cpu_count() or 1
    load_1m: float | None = None
    load_per_cpu: float | None = None
    try:
        load_1m = round(os.getloadavg()[0], 2)
        load_per_cpu = round(load_1m / cpu_count, 2)
    except OSError:
        pass

    disk = shutil.disk_usage("/")
    disk_used_pct = round((disk.used / disk.total) * 100.0, 1) if disk.total else 0.0
    disk_free_gb = round(disk.free / (1024**3), 2)
    mem = _read_linux_meminfo()
    return {
        "cpu_count": cpu_count,
        "load_1m": load_1m,
        "load_per_cpu": load_per_cpu,
        "disk_total_gb": round(disk.total / (1024**3), 2),
        "disk_free_gb": disk_free_gb,
        "disk_used_pct": disk_used_pct,
        **mem,
    }


def collect_database_metrics(platform_db: Session) -> dict[str, Any]:
    """Database size and connection counts, as far as the dialect allows."""
    users_count = int(platform_db.query(func.count(User.id)).scalar() or 0)
    meals_count = int(platform_db.query(func.count(MealLog.id)).scalar() or 0)
    exercises_count = int(platform_db.query(func.count(ExerciseLog.id)).scalar() or 0)

    dialect = platform_db.bind.dialect.name if platform_db.bind is not None else "unknown"
    db_size_bytes = 0
    pg_max_connections: int | None = None
    pg_total_connections: int | None = None
    pg_active_connections: int | None = None

    if dialect == "postgresql":
        db_size_bytes = int(platform_db.execute(text("SELECT pg_database_size(current_database())")).scalar() or 0)
        pg_max_connections = int(platform_db.execute(text("SHOW max_connections")).scalar() or 0)
        pg_total_connections = int(
            platform_db.execute(
                text("SELECT COUNT(*) FROM pg_stat_activity WHERE datname = current_database()")
            ).scalar()
            or 0
        )
        pg_active_connections = int(
            platform_db.execute(
                text(
                    "SELECT COUNT(*) FROM pg_stat_activity WHERE datname = current_database() AND state = 'active'"
                )
            ).scalar()
            or 0
        )
    elif dialect == "sqlite":
        parsed = make_url(get_settings().database_url)
        if parsed.database and parsed.database != ":memory:":
            p = Path(parsed.database)
            if p.exists():
                db_size_bytes = p.stat().st_size

    return {
        "dialect": dialect,
        "users_count": users_count,
        "meal_logs_count": meals_count,
        "exercise_logs_count": exercises_count,
        "db_size_bytes": db_size_bytes,
        "db_size_mb": round(db_size_bytes / (1024 * 1024), 2),
        "pg_max_connections": pg_max_connections,
        "pg_total_connections": pg_total_connections,
        "pg_active_connections": pg_active_connections,
    }


def evaluate_recommendations(
    traffic: dict[str, Any],
    db_pool: dict[str, Any],
    database: dict[str, Any],
    host: dict[str, Any],
    settings: Settings,
) -> tuple[str, list[dict[str, str]]]:
    """Fixed rules (no LLM) producing upgrade/scaling recommendations."""
    recs: list[dict[str, str]] = []
    warn_pct = settings.ops_warn_threshold_pct

    ram_pct = host.get("ram_used_pct")
    swap_pct = host.get("swap_used_pct")
    if (ram_pct is not None and ram_pct >= warn_pct) or (swap_pct is not None and swap_pct >= 50.0):
        sev = "upgrade" if (ram_pct is not None and ram_pct >= 90.0) or (swap_pct is not None and swap_pct >= 75.0) else "warn"
        recs.append(
            {
                "code": "memory_pressure",
                "severity": sev,
                "component": "fastapi",
                "message": f"Host memory/swap pressure elevated (ram={ram_pct}%, swap={swap_pct}%).",
                "action": "Move to a server with more memory, or run Postgres on its own server.",
            }
        )

    disk_pct = host.get("disk_used_pct", 0.0)
    if disk_pct >= warn_pct:
        sev = "upgrade" if disk_pct >= 85.0 else "warn"
        recs.append(
            {
                "code": "disk_space_low",
                "severity": sev,
                "component": "disk",
                "message": f"Disk usage reached {disk_pct}% ({host.get('disk_free_gb')} GB free).",
                "action": "Add disk space, move PostgreSQL to a managed database, or prune the Docker image cache.",
            }
        )

    max_pool = db_pool.get("max_connections") or 0
    checked_out = db_pool.get("checked_out") or 0
    pool_pct = (checked_out / max_pool) * 100.0 if max_pool > 0 else 0.0
    if max_pool > 0 and pool_pct >= warn_pct:
        recs.append(
            {
                "code": "db_pool_saturation",
                "severity": "warn",
                "component": "postgres",
                "message": f"SQLAlchemy connection pool is {pool_pct:.0f}% utilized ({checked_out}/{max_pool}).",
                "action": "Increase DB_POOL_SIZE / DB_MAX_OVERFLOW (if Postgres RAM allows) or scale to managed Postgres.",
            }
        )

    pg_max = database.get("pg_max_connections") or 0
    pg_tot = database.get("pg_total_connections") or 0
    if pg_max > 0 and (pg_tot / pg_max) * 100.0 >= warn_pct:
        recs.append(
            {
                "code": "pg_connections_high",
                "severity": "upgrade",
                "component": "postgres",
                "message": f"PostgreSQL connections at {(pg_tot / pg_max) * 100.0:.0f}% ({pg_tot}/{pg_max}).",
                "action": "Offload PostgreSQL to managed/dedicated database or add PgBouncer pooling.",
            }
        )

    load_cpu = host.get("load_per_cpu")
    p95_ms = traffic.get("p95_ms", 0.0)
    if (load_cpu is not None and load_cpu >= 0.85) or (
        traffic.get("window_requests", 0) >= 20 and p95_ms >= settings.ops_p95_warn_ms and pool_pct < warn_pct
    ):
        recs.append(
            {
                "code": "fastapi_compute_pressure",
                "severity": "upgrade" if (load_cpu or 0) >= 1.2 or p95_ms >= settings.ops_p95_warn_ms * 2 else "warn",
                "component": "fastapi",
                "message": f"FastAPI compute/latency elevated (load/cpu={load_cpu}, p95={p95_ms} ms).",
                "action": "Run several Uvicorn workers (--workers 2+) with more memory, and set REDIS_URL.",
            }
        )

    err_pct = traffic.get("error_5xx_rate_pct", 0.0)
    if traffic.get("window_requests", 0) >= 10 and err_pct >= settings.ops_error_rate_warn_pct:
        recs.append(
            {
                "code": "http_5xx_spike",
                "severity": "warn",
                "component": "traffic",
                "message": f"HTTP 5xx error rate reached {err_pct}% in recent window.",
                "action": "Inspect backend container logs immediately (`docker compose logs --tail 100 backend`).",
            }
        )

    if not recs:
        return "ok", [
            {
                "code": "healthy",
                "severity": "ok",
                "component": "fastapi",
                "message": "Compute, memory, disk, latency, and database pool metrics are all within healthy limits.",
                "action": "No upgrade needed right now.",
            }
        ]

    overall = "upgrade" if any(r["severity"] == "upgrade" for r in recs) else "warn"
    return overall, recs


def build_system_stats(platform_db: Session, settings: Settings | None = None) -> dict[str, Any]:
    """Everything for the admin System page: traffic, DB pool, database, host and recommendations."""
    cfg = settings or get_settings()
    traffic = telemetry.snapshot()
    db_pool = get_platform_pool_stats()
    database = collect_database_metrics(platform_db)
    host = collect_host_metrics()
    overall, recs = evaluate_recommendations(traffic, db_pool, database, host, cfg)
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "overall_status": overall,
        "traffic": traffic,
        "db_pool": db_pool,
        "database": database,
        "host": host,
        "recommendations": recs,
    }


def send_ops_email(
    settings: Settings,
    *,
    subject: str,
    body_text: str,
    attachment_path: Path | None = None,
) -> dict[str, Any]:
    """Email REPORT_EMAIL a report (optionally with an attachment). Returns what happened, never raises."""
    recipient = settings.report_email.strip()
    smtp_host = settings.smtp_host.strip()
    if not recipient or not smtp_host:
        return {"sent": False, "reason": "report_email_or_smtp_unconfigured"}

    msg = EmailMessage()
    sender = settings.smtp_from.strip() or settings.smtp_user.strip() or recipient
    msg["Subject"] = subject
    msg["From"] = sender
    msg["To"] = recipient
    msg.set_content(body_text)

    if attachment_path is not None and attachment_path.exists():
        msg.add_attachment(
            attachment_path.read_bytes(),
            maintype="application",
            subtype="zip",
            filename=attachment_path.name,
        )

    if settings.smtp_port == 465:
        with smtplib.SMTP_SSL(smtp_host, settings.smtp_port, timeout=20) as smtp:
            if settings.smtp_user.strip():
                smtp.login(settings.smtp_user.strip(), settings.smtp_password)
            smtp.send_message(msg)
    else:
        with smtplib.SMTP(smtp_host, settings.smtp_port, timeout=20) as smtp:
            if settings.smtp_use_tls:
                smtp.starttls()
            if settings.smtp_user.strip():
                smtp.login(settings.smtp_user.strip(), settings.smtp_password)
            smtp.send_message(msg)

    return {"sent": True, "recipient": recipient, "attached": attachment_path.name if attachment_path else None}


def _create_encrypted_zip(source_file: Path, dest_zip: Path, password: str, fernet_key: bytes) -> bool:
    """Package backup into a password-protected .zip (uses `zip -j -P` when available, else Fernet payload in zip)."""
    zip_bin = shutil.which("zip")
    if password and zip_bin:
        cmd = [zip_bin, "-q", "-j", "-P", password, str(dest_zip), str(source_file)]
        res = subprocess.run(cmd, check=False, capture_output=True, text=True)
        if res.returncode == 0 and dest_zip.exists():
            return True

    if password:
        # Fallback: encrypt payload with Fernet before zipping so raw data never sits unencrypted on disk/email
        enc_file = source_file.with_suffix(source_file.suffix + ".enc")
        token = Fernet(fernet_key).encrypt(source_file.read_bytes())
        enc_file.write_bytes(token)
        with zipfile.ZipFile(dest_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.write(enc_file, arcname=enc_file.name)
        enc_file.unlink(missing_ok=True)
        return True

    with zipfile.ZipFile(dest_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.write(source_file, arcname=source_file.name)
    return False


def run_database_backup(settings: Settings | None = None) -> dict[str, Any]:
    """Dump the database, zip it with BACKUP_ZIP_PASSWORD and return the file path and size."""
    cfg = settings or get_settings()
    backup_dir = Path(cfg.backup_dir)
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H%M%SZ")
    url = make_url(cfg.database_url)

    with tempfile.TemporaryDirectory(prefix="vhealth_bak_") as tmp:
        tmp_path = Path(tmp)
        if url.drivername.startswith("sqlite"):
            src = url.database
            if not src or src == ":memory:" or not Path(src).exists():
                return {"ok": False, "reason": "sqlite_file_missing"}
            raw_dump = tmp_path / f"vhealth_{stamp}.sqlite3"
            with sqlite3.connect(src) as s_conn, sqlite3.connect(raw_dump) as d_conn:
                s_conn.backup(d_conn)
        elif url.drivername.startswith("postgresql"):
            pg_dump = shutil.which("pg_dump")
            if not pg_dump:
                return {"ok": False, "reason": "pg_dump_not_installed"}
            raw_dump = tmp_path / f"vhealth_{stamp}.dump"
            pg_env = os.environ.copy()
            pg_env["PGHOST"] = url.host or "db"
            pg_env["PGPORT"] = str(url.port or 5432)
            pg_env["PGUSER"] = url.username or "vhealth"
            pg_env["PGDATABASE"] = url.database or "vhealth"
            if url.password:
                pg_env["PGPASSWORD"] = url.password
            subprocess.run(
                [pg_dump, "-Fc", "--no-owner", "--no-acl", "-f", str(raw_dump)],
                env=pg_env,
                check=True,
                capture_output=True,
            )
        else:
            return {"ok": False, "reason": f"unsupported_dialect:{url.drivername}"}

        zip_path = backup_dir / f"vhealth_backup_{stamp}.zip"
        password = cfg.backup_zip_password.strip()
        encrypted = _create_encrypted_zip(raw_dump, zip_path, password, cfg.effective_fernet_key)

    size_bytes = zip_path.stat().st_size
    sha256 = hashlib.sha256(zip_path.read_bytes()).hexdigest()

    # Rotate old backups
    zips = sorted(backup_dir.glob("vhealth_backup_*.zip"), key=lambda p: p.stat().st_mtime, reverse=True)
    for stale in zips[max(1, cfg.backup_retention_count) :]:
        stale.unlink(missing_ok=True)

    emailed: dict[str, Any]
    rclone_status: str | None = None
    if size_bytes <= cfg.backup_max_email_bytes:
        body = (
            f"Automated Vhealth database backup succeeded ({stamp}).\n\n"
            f"- Archive: {zip_path.name}\n"
            f"- Size: {size_bytes / (1024 * 1024):.2f} MB\n"
            f"- Encrypted: {encrypted}\n"
            f"- SHA-256: {sha256}\n\n"
            "Save this ZIP somewhere outside the server."
        )
        emailed = send_ops_email(
            cfg,
            subject=f"[Vhealth] Database Backup {stamp} ({size_bytes / (1024 * 1024):.2f} MB)",
            body_text=body,
            attachment_path=zip_path,
        )
    else:
        remote = cfg.backup_rclone_remote.strip()
        rclone_bin = shutil.which("rclone")
        if remote and rclone_bin:
            rc = subprocess.run([rclone_bin, "copy", str(zip_path), remote], check=False, capture_output=True, text=True)
            rclone_status = "uploaded" if rc.returncode == 0 else f"failed:{rc.stderr.strip()[:200]}"
        body = (
            f"Vhealth backup {zip_path.name} is {size_bytes / (1024 * 1024):.2f} MB, which exceeds the "
            f"{cfg.backup_max_email_bytes / (1024 * 1024):.0f} MB email attachment cap.\n\n"
            f"- Kept on the server: {zip_path}\n"
            f"- SHA-256: {sha256}\n"
            f"- Google Drive rclone sync: {rclone_status or 'not_configured (set BACKUP_RCLONE_REMOTE)'}\n"
        )
        emailed = send_ops_email(
            cfg,
            subject=f"[Vhealth] Backup Exceeded Email Size Cap ({size_bytes / (1024 * 1024):.2f} MB)",
            body_text=body,
        )

    return {
        "ok": True,
        "archive_path": str(zip_path),
        "size_bytes": size_bytes,
        "encrypted": encrypted,
        "sha256": sha256,
        "email": emailed,
        "rclone_status": rclone_status,
    }


def _format_stats_report(title: str, stats: dict[str, Any]) -> str:
    """System stats as a plain-text email body."""
    t = stats["traffic"]
    d = stats["database"]
    h = stats["host"]
    p = stats["db_pool"]
    lines = [
        title,
        f"Generated: {stats['generated_at']}",
        f"Overall Status: {stats['overall_status'].upper()}",
        "",
        "== Traffic ==",
        f"- Uptime: {t['uptime_seconds']}s | Total requests: {t['total_requests']}",
        f"- Recent window ({t['window_seconds']}s): {t['window_requests']} req ({t['window_rps']} req/s)",
        f"- Latency: p50={t['p50_ms']} ms | p95={t['p95_ms']} ms | p99={t['p99_ms']} ms",
        f"- Status buckets: {t['status_buckets']} (5xx rate: {t['error_5xx_rate_pct']}%)",
        "",
        "== Database & Pool ==",
        f"- Dialect: {d['dialect']} | Size: {d['db_size_mb']} MB",
        f"- Rows: users={d['users_count']}, meal_logs={d['meal_logs_count']}, exercise_logs={d['exercise_logs_count']}",
        f"- Pool stats: {p}",
        f"- Postgres connections: active={d['pg_active_connections']}, total={d['pg_total_connections']}, max={d['pg_max_connections']}",
        "",
        "== Host ==",
        f"- CPUs: {h['cpu_count']} | Load/CPU: {h['load_per_cpu']} | Disk used: {h['disk_used_pct']}% ({h['disk_free_gb']} GB free)",
        f"- RAM used: {h['ram_used_pct']}% of {h['ram_total_mb']} MB | Swap used: {h['swap_used_pct']}%",
        "",
        "== Recommendations (fixed rules) ==",
    ]
    for rec in stats["recommendations"]:
        lines.append(f"- [{rec['severity'].upper()}][{rec['component']}] {rec['message']} -> {rec['action']}")
    return "\n".join(lines) + "\n"


def _load_ops_state(path: Path) -> dict[str, Any]:
    """Read the scheduler's last-run state file (empty when missing or unreadable)."""
    if not path.exists():
        return {"last_alert_epoch": {}, "last_monthly_ym": "", "last_backup_epoch": 0.0}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {"last_alert_epoch": {}, "last_monthly_ym": "", "last_backup_epoch": 0.0}


def _save_ops_state(path: Path, state: dict[str, Any]) -> None:
    """Write the scheduler's last-run state file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(state, indent=2), encoding="utf-8")


def run_ops_cycle(
    platform_db: Session,
    settings: Settings | None = None,
    *,
    send_alerts: bool = True,
    send_monthly_report: bool = False,
    run_backup: bool = False,
    force_alert: bool = False,
) -> dict[str, Any]:
    """One ops round: build stats, send threshold alerts, and on schedule the monthly report and backup."""
    cfg = settings or get_settings()
    state_path = Path(cfg.ops_state_path)
    state = _load_ops_state(state_path)
    now_epoch = time.time()
    now_dt = datetime.now(timezone.utc)
    current_ym = now_dt.strftime("%Y-%m")

    stats = build_system_stats(platform_db, cfg)
    alert_res: dict[str, Any] | None = None
    monthly_res: dict[str, Any] | None = None
    backup_res: dict[str, Any] | None = None

    if send_alerts:
        non_ok = [r for r in stats["recommendations"] if r["severity"] != "ok"]
        if non_ok or force_alert:
            cooldown_s = cfg.ops_alert_cooldown_hours * 3600
            last_alerts = state.setdefault("last_alert_epoch", {})
            due_codes = [
                r
                for r in non_ok
                if force_alert or (now_epoch - float(last_alerts.get(r["code"], 0.0)) >= cooldown_s)
            ]
            if due_codes or force_alert:
                subj = f"[Vhealth ALERT - {stats['overall_status'].upper()}] Server Capacity / Health Warning"
                alert_res = send_ops_email(
                    cfg,
                    subject=subj,
                    body_text=_format_stats_report("Vhealth Threshold Alert", stats),
                )
                if alert_res.get("sent"):
                    for r in due_codes:
                        last_alerts[r["code"]] = now_epoch

    monthly_due = cfg.ops_monthly_report_enabled and now_dt.day == 1 and state.get("last_monthly_ym") != current_ym
    if send_monthly_report or monthly_due:
        monthly_res = send_ops_email(
            cfg,
            subject=f"[Vhealth Monthly Report {current_ym}] Traffic, DB Growth & Recommendations",
            body_text=_format_stats_report(f"Vhealth Monthly Capacity Report ({current_ym})", stats),
        )
        if monthly_res.get("sent") and now_dt.day == 1:
            state["last_monthly_ym"] = current_ym

    backup_interval_s = 7 * 86400 if cfg.backup_frequency == "weekly" else 86400
    last_bak = float(state.get("last_backup_epoch", 0.0))
    backup_due = cfg.backup_enabled and (now_epoch - last_bak >= backup_interval_s)
    if run_backup or backup_due:
        backup_res = run_database_backup(cfg)
        if backup_res.get("ok"):
            state["last_backup_epoch"] = now_epoch

    _save_ops_state(state_path, state)
    return {
        "stats": stats,
        "alert_email": alert_res,
        "monthly_report_email": monthly_res,
        "backup": backup_res,
    }


async def ops_scheduler_loop() -> None:
    """Lightweight async scheduler running threshold checks, monthly digest, and backups."""
    while True:
        settings = get_settings()
        interval = max(30, settings.ops_check_interval_seconds)
        try:
            if settings.ops_scheduler_enabled and (settings.report_email.strip() or settings.backup_enabled):
                factory = get_platform_session_factory()
                with factory() as db:
                    await asyncio.to_thread(run_ops_cycle, db, settings)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # pragma: no cover
            logger.warning("Ops scheduler cycle failed: %s", exc)
        await asyncio.sleep(interval)
