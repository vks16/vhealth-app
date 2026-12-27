# VHealth server

FastAPI backend with the REST API (`/api/v1`), the MCP server (`/mcp`) and the hosted sign-in pages. How it fits together is in [`docs/architecture.md`](../docs/architecture.md).

## Quick Start (Docker Compose)

```bash
cd server
cp .env.example .env   # then set JWT_SECRET

# Default: FastAPI backend + SQLite
docker compose up --build

# FastAPI backend + PostgreSQL 16
# Set DATABASE_URL=postgresql+psycopg://vhealth:vhealth@db:5432/vhealth in .env
docker compose --profile postgres up --build

# With a local Ollama model for the AI endpoints
docker compose --profile postgres --profile local-llm up --build
```

Interactive Swagger docs are served at `http://localhost:8000/docs`, health check at `GET /health`, REST endpoints under `/api/v1`, and Streamable HTTP MCP at `/mcp`.

## Local Development & Tests

```bash
cd server
uv venv --python 3.12 .venv
source .venv/bin/activate
uv pip install -e ".[dev]"
alembic upgrade head
pytest
```
