"""Customer-owned database pools are bounded: idle pools close, and a cap drops the least recently used."""
from __future__ import annotations

from app.core.config import get_settings
from app.db import session as db_session_module


def test_byo_pools_are_capped_and_idle_ones_closed(tmp_path, monkeypatch):
    monkeypatch.setenv("BYO_POOL_MAX_ENGINES", "2")
    monkeypatch.setenv("BYO_POOL_IDLE_SECONDS", "600")
    get_settings.cache_clear()
    db_session_module.dispose_all_engines()
    clock = [1000.0]
    monkeypatch.setattr(db_session_module, "_clock", lambda: clock[0])
    urls = [f"sqlite:///{tmp_path / f'customer{i}.db'}" for i in range(4)]
    open_urls = lambda: set(db_session_module._byo_engines)  # noqa: E731

    try:
        db_session_module.get_byo_session_factory(urls[0]); clock[0] += 1
        db_session_module.get_byo_session_factory(urls[1]); clock[0] += 1
        db_session_module.get_byo_session_factory(urls[0]); clock[0] += 1  # customer 0 used again: most recent
        db_session_module.get_byo_session_factory(urls[2])                  # cap of 2 drops customer 1 (least recent)
        assert open_urls() == {urls[0], urls[2]}

        clock[0] += 601
        db_session_module.get_byo_session_factory(urls[3])                  # both others idle > 600 s: closed
        assert open_urls() == {urls[3]}

        # A dropped pool reopens on demand (and its tables are still there).
        assert db_session_module.get_byo_session_factory(urls[1]) is not None
        assert open_urls() == {urls[1], urls[3]}
    finally:
        db_session_module.dispose_all_engines()
        get_settings.cache_clear()
