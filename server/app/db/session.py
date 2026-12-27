"""Database engines and sessions.

- The platform database (``DATABASE_URL``): one pooled engine per process.
- Customer-owned ("bring your own") databases for remote_sql storage: one small pool per URL,
  closed when idle and capped in number (BYO_POOL_IDLE_SECONDS / BYO_POOL_MAX_ENGINES).
"""
from __future__ import annotations

import threading
import time
from pathlib import Path

from sqlalchemy import (
    CheckConstraint,
    Column,
    Engine,
    ForeignKey,
    Index,
    MetaData,
    Table,
    UniqueConstraint,
    create_engine,
    event,
    inspect,
    text,
)
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import get_settings
from app.db.base import Base
import app.models  # noqa: F401

DOMAIN_TABLE_NAMES = {
    "user_nutrition_profiles",
    "meal_logs",
    "meal_items",
    "exercise_logs",
    "body_metric_logs",
    "habit_logs",
}

_engine_lock = threading.Lock()
_platform_url_seen: str | None = None
_platform_engine: Engine | None = None
_platform_session_factory: sessionmaker[Session] | None = None
_byo_engines: dict[str, Engine] = {}
_byo_factories: dict[str, sessionmaker[Session]] = {}
_byo_last_used: dict[str, float] = {}


def _clock() -> float:
    """Monotonic time; a function so tests can replace it to fake idle time."""
    return time.monotonic()


def _configure_sqlite_pragma(engine: Engine) -> None:
    """Turn on foreign-key enforcement for SQLite connections (it's off by default)."""
    if engine.dialect.name != "sqlite":
        return

    @event.listens_for(engine, "connect")
    def _set_sqlite_pragma(dbapi_connection, _connection_record):
        """Run ``PRAGMA foreign_keys=ON`` on each new SQLite connection."""
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()


def _create_engine_for_url(
    database_url: str,
    *,
    pool_timeout: int | None = None,
    use_platform_pool: bool = False,
) -> Engine:
    """Create an engine with the right pool settings for the URL.

    SQLite gets its directory created and no pool sizing; Postgres gets the platform pool sizes
    (``use_platform_pool``) or the small BYO pool, and ``pool_timeout`` when given.
    """
    url = make_url(database_url)
    kwargs: dict = {"pool_pre_ping": True}
    if url.drivername.startswith("sqlite"):
        db_path = url.database
        if db_path and db_path != ":memory:":
            Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        kwargs["connect_args"] = {"check_same_thread": False}
    else:
        settings = get_settings()
        timeout_val = pool_timeout if pool_timeout is not None else settings.db_pool_timeout
        kwargs["connect_args"] = {"connect_timeout": timeout_val}
        if use_platform_pool:
            kwargs["pool_size"] = settings.db_pool_size
            kwargs["max_overflow"] = settings.db_max_overflow
            kwargs["pool_timeout"] = timeout_val
            kwargs["pool_recycle"] = settings.db_pool_recycle
        else:
            # Small pool for customer-owned databases: at most 3 connections per database per process.
            kwargs["pool_size"] = 1
            kwargs["max_overflow"] = 2
            kwargs["pool_timeout"] = timeout_val
            kwargs["pool_recycle"] = settings.db_pool_recycle
    engine = create_engine(database_url, **kwargs)
    _configure_sqlite_pragma(engine)
    return engine


def get_platform_engine() -> Engine:
    """The process's platform database engine, rebuilt if DATABASE_URL changed (tests switch it)."""
    global _platform_url_seen, _platform_engine, _platform_session_factory
    url = get_settings().database_url
    with _engine_lock:
        if _platform_engine is None or _platform_url_seen != url:
            if _platform_engine is not None:
                _platform_engine.dispose()
            _platform_engine = _create_engine_for_url(url, use_platform_pool=True)
            _platform_session_factory = sessionmaker(
                bind=_platform_engine, autocommit=False, autoflush=False, expire_on_commit=False
            )
            _platform_url_seen = url
        return _platform_engine


def get_platform_pool_stats() -> dict:
    """Connection-pool numbers for the admin System page (size, checked out, overflow)."""
    engine = get_platform_engine()
    pool = engine.pool
    stats: dict = {
        "dialect": engine.dialect.name,
        "pool_class": type(pool).__name__,
    }
    if hasattr(pool, "size"):
        base_size = int(pool.size())
        overflow = int(pool.overflow()) if hasattr(pool, "overflow") else 0
        checkedout = int(pool.checkedout()) if hasattr(pool, "checkedout") else 0
        checkedin = int(pool.checkedin()) if hasattr(pool, "checkedin") else 0
        max_overflow = int(getattr(pool, "_max_overflow", 0))
        stats.update(
            {
                "pool_size": base_size,
                "max_overflow": max_overflow,
                "max_connections": base_size + max_overflow,
                "checked_out": checkedout,
                "checked_in": checkedin,
                "current_overflow": max(0, overflow),
            }
        )
    return stats


def get_platform_session_factory() -> sessionmaker[Session]:
    """The sessionmaker bound to the platform engine."""
    get_platform_engine()
    assert _platform_session_factory is not None
    return _platform_session_factory


def build_byo_domain_metadata() -> MetaData:
    """Clone domain tables without cross-DB FKs to platform tables (users/catalog)."""
    byo_meta = MetaData()
    for table_name in DOMAIN_TABLE_NAMES:
        orig = Base.metadata.tables[table_name]
        cols: list[Column] = []
        for col in orig.columns:
            args = []
            # Keep intra-domain FKs (e.g., meal_items.meal_log_id -> meal_logs.id)
            for fk in col.foreign_keys:
                target_tbl = fk.column.table.name
                if target_tbl in DOMAIN_TABLE_NAMES:
                    args.append(ForeignKey(f"{target_tbl}.{fk.column.name}", ondelete=fk.ondelete))
            cols.append(
                Column(
                    col.name,
                    col.type,
                    *args,
                    primary_key=col.primary_key,
                    nullable=col.nullable,
                    default=col.default,
                    server_default=col.server_default,
                    autoincrement=col.autoincrement,
                    unique=col.unique,
                )
            )
        constraints = []
        for c in orig.constraints:
            if isinstance(c, CheckConstraint):
                constraints.append(CheckConstraint(c.sqltext, name=c.name))
            elif isinstance(c, UniqueConstraint):
                constraints.append(UniqueConstraint(*[col.name for col in c.columns], name=c.name))
        tbl = Table(table_name, byo_meta, *cols, *constraints)
        for idx in orig.indexes:
            Index(idx.name, *[tbl.c[col.name] for col in idx.columns], unique=idx.unique)
    return byo_meta


def ensure_byo_schema(engine: Engine) -> None:
    """Create the domain tables in a customer-owned database and add any nullable columns added since (BYO databases don't run Alembic)."""
    byo_meta = build_byo_domain_metadata()
    byo_meta.create_all(bind=engine)
    # BYO databases never run Alembic, so columns added to domain models later must be added here.
    # shortcut: only nullable columns are auto-added; a new NOT NULL domain column needs a backfill step here.
    inspector = inspect(engine)
    quote = engine.dialect.identifier_preparer.quote
    with engine.begin() as conn:
        for table in byo_meta.sorted_tables:
            existing = {c["name"] for c in inspector.get_columns(table.name)}
            for col in table.columns:
                if col.name not in existing and col.nullable:
                    conn.execute(text(
                        f"ALTER TABLE {quote(table.name)} ADD COLUMN {quote(col.name)} "
                        f"{col.type.compile(dialect=engine.dialect)}"
                    ))


def _evict_byo_engine(database_url: str) -> None:
    """Close and forget the pool for one customer database URL."""
    _byo_engines.pop(database_url).dispose()
    _byo_factories.pop(database_url, None)
    _byo_last_used.pop(database_url, None)


def get_byo_session_factory(database_url: str) -> sessionmaker[Session]:
    """Session factory for a customer-owned database. Pools are bounded: idle ones are
    closed and the least recently used is dropped when the cap is reached."""
    settings = get_settings()
    now = _clock()
    with _engine_lock:
        # shortcut: idle pools close on the next BYO request, not on a timer; add a sweep to the
        # ops loop if customer databases complain about idle connections.
        for url, last in list(_byo_last_used.items()):
            if url != database_url and now - last > settings.byo_pool_idle_seconds:
                _evict_byo_engine(url)
        if database_url not in _byo_factories:
            while len(_byo_engines) >= settings.byo_pool_max_engines:
                _evict_byo_engine(min(_byo_last_used, key=_byo_last_used.__getitem__))
            eng = _create_engine_for_url(database_url, pool_timeout=5)
            ensure_byo_schema(eng)
            _byo_engines[database_url] = eng
            _byo_factories[database_url] = sessionmaker(
                bind=eng, autocommit=False, autoflush=False, expire_on_commit=False
            )
        _byo_last_used[database_url] = now
        return _byo_factories[database_url]


def dispose_all_engines() -> None:
    """Close every engine (platform and BYO); used at shutdown and between tests."""
    global _platform_engine, _platform_session_factory, _platform_url_seen
    with _engine_lock:
        if _platform_engine is not None:
            _platform_engine.dispose()
        _platform_engine = None
        _platform_session_factory = None
        _platform_url_seen = None
        for eng in _byo_engines.values():
            eng.dispose()
        _byo_engines.clear()
        _byo_factories.clear()
        _byo_last_used.clear()
