"""Settings read from environment variables / ``.env`` (pydantic-settings). Every option is listed in server/.env.example."""
from __future__ import annotations

import base64
import hashlib
from functools import lru_cache
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """All server configuration. Field names map to upper-case environment variables (``database_url`` -> ``DATABASE_URL``)."""
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_name: str = "Vhealth API"
    api_v1_prefix: str = "/api/v1"
    debug: bool = False

    # Platform database (SQLite default; PostgreSQL via DATABASE_URL)
    database_url: str = "sqlite:///./data/nutrition.db"
    db_pool_size: int = 10
    db_max_overflow: int = 15
    db_pool_timeout: int = 10
    db_pool_recycle: int = 1800
    # Customer-owned (remote_sql) databases: pools idle this long are closed, and at most this many
    # stay open per API process (each holds up to 3 connections). Raise with the server.
    byo_pool_idle_seconds: int = 600
    byo_pool_max_engines: int = Field(default=20, ge=1)

    # Auth & crypto
    jwt_secret: str = Field(min_length=32)  # no default: the server refuses to start without one
    jwt_algorithm: str = "HS256"
    jwt_access_token_expire_seconds: int = 900
    refresh_token_expire_days: int = 30
    remote_db_encryption_key: str = ""

    # Anti-bot / CORS / Proxy
    cors_origins: str = "https://www.example.com,https://console.example.com,https://admin.example.com,http://localhost:3000,http://localhost:5173,http://localhost:5174"
    captcha_enabled: bool = False
    turnstile_secret_key: str = ""
    turnstile_site_key: str = ""
    max_body_bytes: int = 1_048_576  # 1 MiB

    # Optional external Redis for multi-instance rate limiting
    redis_url: str = ""

    # Rate limit defaults (requests, window_seconds)
    rate_limit_enabled: bool = True
    rl_register_limit: int = 5
    rl_register_window_seconds: int = 900
    rl_login_limit: int = 10
    rl_login_window_seconds: int = 900
    rl_refresh_limit: int = 30
    rl_refresh_window_seconds: int = 900
    rl_write_limit: int = 120
    rl_write_window_seconds: int = 3600
    rl_dashboard_limit: int = 60
    rl_dashboard_window_seconds: int = 60
    rl_mcp_limit: int = 120
    rl_mcp_window_seconds: int = 60
    rl_llm_limit: int = 60
    rl_llm_window_seconds: int = 3600

    # Premium-only OpenAI-compatible LLM
    llm_base_url: str = "http://llm:11434/v1"
    llm_api_key: str = Field(default="ollama")
    llm_model: str = "qwen2.5:1.5b"
    llm_timeout_seconds: float = 60.0

    # Operations monitoring, email alerts, & encrypted backups (no LLM calls)
    admin_api_key: str = ""
    report_email: str = ""
    # Where people write to get a disabled or suspended account back (shown on sign-in and in emails).
    support_email: str = "support@example.com"
    ops_scheduler_enabled: bool = True
    ops_check_interval_seconds: int = 300
    ops_alert_cooldown_hours: int = 12
    ops_monthly_report_enabled: bool = True
    ops_warn_threshold_pct: float = 75.0
    ops_p95_warn_ms: float = 800.0
    ops_error_rate_warn_pct: float = 2.0
    ops_state_path: str = "./data/ops_state.json"

    backup_enabled: bool = True
    backup_frequency: Literal["daily", "weekly"] = "daily"
    backup_dir: str = "./data/backups"
    backup_zip_password: str = ""
    backup_max_email_bytes: int = 20 * 1024 * 1024
    backup_retention_count: int = 7
    backup_rclone_remote: str = ""

    # Hosted identity & OAuth
    oauth_issuer: str = "https://api.example.com"
    google_client_id: str = ""
    google_client_secret: str = ""
    oauth_access_token_ttl_seconds: int = 900
    oauth_refresh_token_ttl_days: int = 30
    oauth_jwks_cache_seconds: int = 300
    # Developer console (console/): invite links, billing return URLs, hosted pages' console link.
    console_base_url: str = "https://console.example.com"
    # Platform admin site (admin/).
    admin_base_url: str = "https://admin.example.com"
    account_base_url: str = "https://api.example.com"
    session_cookie_secure: bool = True
    session_cookie_samesite: str = "lax"
    csrf_enabled: bool = True
    email_verification_required: bool = True
    platform_admin_emails: str = ""

    # SMTP
    smtp_host: str = "smtp.gmail.com"
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = ""
    smtp_from: str = ""
    smtp_use_tls: bool = True  # STARTTLS (port 587)
    smtp_use_ssl: bool = False  # implicit TLS; also on automatically for port 465

    # Support IMAP
    support_imap_host: str = "imap.gmail.com"
    support_imap_user: str = ""
    support_imap_password: str = ""

    # Payments: installed methods switched on, in the order customers see them.
    # Keys: upi, paypal, razorpay (app/payments/registry.py). UPI and PayPal details are set in admin Settings.
    payment_providers: str = "upi,paypal"
    # GST charged on INR prices (India). Prices are entered GST-inclusive; this splits them into base + GST.
    gst_rate_percent: int = Field(default=18, ge=0, le=100)

    # Razorpay (only used when "razorpay" is in PAYMENT_PROVIDERS)
    razorpay_key_id: str = ""
    razorpay_key_secret: str = ""
    razorpay_webhook_secret: str = ""

    # S3-compatible object storage (Cloudflare R2, AWS S3, ...) for payment-proof screenshots.
    # Uploads are offered only when bucket and keys are set. R2 endpoint: https://<account>.r2.cloudflarestorage.com
    object_storage_endpoint: str = ""
    object_storage_region: str = "auto"
    object_storage_bucket: str = ""
    object_storage_access_key_id: str = ""
    object_storage_secret_access_key: str = ""

    # GitHub dispatch: tells the website's repository to rebuild when pricing is published
    github_dispatch_token: str = ""
    github_repo: str = ""

    # Pricing
    pricing_public_url: str = "https://api.example.com/api/v1/public/pricing"

    # Worker
    worker_poll_seconds: int = 30

    # Trial
    trial_default_days: int = 14

    # OAuth rate limits
    rl_oauth_authorize_limit: int = 30
    rl_oauth_authorize_window_seconds: int = 900
    rl_oauth_token_limit: int = 60
    rl_oauth_token_window_seconds: int = 900
    rl_oauth_revoke_limit: int = 60
    rl_oauth_revoke_window_seconds: int = 900

    @property
    def cors_origin_list(self) -> list[str]:
        """CORS_ORIGINS split into a list."""
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def effective_fernet_key(self) -> bytes:
        """Key for encrypting stored secrets (customer database URLs, two-step sign-in keys): REMOTE_DB_ENCRYPTION_KEY, or one derived from JWT_SECRET."""
        raw = self.remote_db_encryption_key.strip()
        if raw:
            return raw.encode("utf-8")
        digest = hashlib.sha256(self.jwt_secret.encode("utf-8")).digest()
        return base64.urlsafe_b64encode(digest)


@lru_cache
def get_settings() -> Settings:
    """The process's settings, read once and cached (tests clear the cache after changing env vars)."""
    return Settings()
