#!/usr/bin/env sh
set -eu

if [ -n "${DATABASE_URL:-}" ] && echo "$DATABASE_URL" | grep -qi "^postgresql"; then
  python - <<'PY'
import os, time
from urllib.parse import urlparse
import socket

url = urlparse(os.environ["DATABASE_URL"])
host = url.hostname or "db"
port = url.port or 5432
deadline = time.time() + 45
while time.time() < deadline:
    try:
        with socket.create_connection((host, port), timeout=2):
            break
    except OSError:
        time.sleep(1)
else:
    raise SystemExit(f"Timed out waiting for Postgres at {host}:{port}")
PY
fi

alembic upgrade head
exec uvicorn app.main:app --host 0.0.0.0 --port 8000 --proxy-headers --forwarded-allow-ips="${FORWARDED_ALLOW_IPS:-127.0.0.1}"
