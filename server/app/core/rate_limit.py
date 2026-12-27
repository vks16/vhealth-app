"""Sliding-window rate limits: Redis when REDIS_URL is set (shared across processes), else in memory per process."""
from __future__ import annotations

import math
import threading
import time
from collections import defaultdict, deque

from app.core.config import get_settings
from app.core.errors import VhealthError

try:
    import redis as redis_lib
except ImportError:  # pragma: no cover
    redis_lib = None


class RateLimiter:
    """Sliding-window rate & daily quota limiter (in-process default, Redis optional)."""

    def __init__(self) -> None:
        """Create an empty limiter; the Redis client is made on first use."""
        self._lock = threading.Lock()
        self._buckets: dict[str, deque[float]] = defaultdict(deque)
        self._redis_client = None
        self._redis_url_seen = ""

    def _get_redis(self):
        """The Redis client for REDIS_URL, or None to use the in-memory buckets."""
        url = get_settings().redis_url.strip()
        if not url or redis_lib is None:
            return None
        if self._redis_client is None or self._redis_url_seen != url:
            self._redis_client = redis_lib.from_url(url, decode_responses=True)
            self._redis_url_seen = url
        return self._redis_client

    def reset(self) -> None:
        """Forget every in-memory bucket (tests)."""
        with self._lock:
            self._buckets.clear()

    def check(self, key: str, limit: int, window_seconds: int, code: str = "rate_limited") -> None:
        """Count one hit for ``key`` and refuse when it exceeds ``limit`` within ``window_seconds``.

        Raises:
            VhealthError(429, code): with ``Retry-After``; skipped entirely when RATE_LIMIT_ENABLED is false.
        """
        settings = get_settings()
        if not settings.rate_limit_enabled or limit <= 0:
            return

        client = self._get_redis()
        if client is not None:
            now_ms = int(time.time() * 1000)
            window_ms = window_seconds * 1000
            rkey = f"vhealth:rl:{key}"
            pipe = client.pipeline()
            pipe.zremrangebyscore(rkey, 0, now_ms - window_ms)
            pipe.zcard(rkey)
            pipe.zadd(rkey, {f"{now_ms}:{id(pipe)}": now_ms})
            pipe.expire(rkey, window_seconds + 1)
            _, current_count, _, _ = pipe.execute()
            if int(current_count) >= limit:
                raise VhealthError(
                    429,
                    code,
                    "Rate limit exceeded. Please retry later.",
                    details={"limit": limit, "window_seconds": window_seconds},
                    headers={"Retry-After": str(max(1, window_seconds))},
                )
            return

        now = time.monotonic()
        cutoff = now - window_seconds
        with self._lock:
            q = self._buckets[key]
            while q and q[0] <= cutoff:
                q.popleft()
            if len(q) >= limit:
                retry_after = max(1, math.ceil(window_seconds - (now - q[0])))
                raise VhealthError(
                    429,
                    code,
                    "Rate limit exceeded. Please retry later.",
                    details={"limit": limit, "window_seconds": window_seconds},
                    headers={"Retry-After": str(retry_after)},
                )
            q.append(now)


rate_limiter = RateLimiter()
