# VHealth

VHealth is a nutrition and exercise tracker built as an API first. You can log meals and workouts from an app, in plain English through a language model, or from your own AI agent over the Model Context Protocol (MCP).

It is a personal learning project by Vishal Kumar Sharma, built with Claude Code, Cursor and OpenCode as coding tools. This repository is a cleaned copy of the private one it was developed in, so its history starts with a single commit.

## What it does

- **Tracks food and exercise:** meals, nutrients, workouts, body measurements and habits, with a daily summary and a dashboard by day, week or month.
- **Reads plain English:** "2 rotis with dal at 1:30 pm" becomes a logged meal with items and nutrients.
- **Works with AI agents:** an MCP server with 17 tools lets an agent log and read data for the person who connected it.
- **Lets other apps use it:** hosted sign-in, an OAuth 2.0 provider with PKCE, organizations, scoped tokens and usage metering.
- **Has two web apps:** a developer console and an admin site, including orders, coupons, support tickets and Indian GST invoices.

## How it is built

| Part | Folder | Built with |
|---|---|---|
| API, MCP server and background worker | `server/` | Python 3.12, FastAPI, Pydantic v2, SQLAlchemy 2, Alembic, PostgreSQL or SQLite, Docker Compose |
| Developer console | `console/` | React, TypeScript, Vite, Tailwind CSS |
| Admin site | `admin/` | React, TypeScript, Vite, Tailwind CSS |
| Components and API client used by both sites | `packages/shared/` | React, TypeScript |

API routes stay thin and call one service module per area (`server/app/services/`). REST and MCP use the same services, so both follow the same rules. More in [docs/architecture.md](docs/architecture.md).

## How the AI parts work

- **Structured output:** the model must answer with JSON that matches a Pydantic model. If it doesn't, the server sends the validation error back once and asks again. If the second answer is wrong too, the request fails with a clear error and the entry is marked as failed.
- **Known foods first:** when a food is in the catalog and the portion has a weight, nutrients come from the catalog and not from the model's estimate.
- **Any OpenAI-compatible model:** the model is chosen with three environment variables, so a local Ollama model and a cloud model use the same code.
- **Limits before the call:** the plan and the remaining AI credits are checked before a request reaches the model.
- **Identity stays with the token:** MCP tools never accept a user id. Every call works only on the data of the person whose token it carries.

The details, with the full list of tools, are in [docs/ai-and-mcp.md](docs/ai-and-mcp.md).

## How it is tested

Nearly 200 server tests run on SQLite and again on PostgreSQL in GitHub Actions, and the web apps are type-checked, linted, tested and built. In the AI tests the model's replies are fixed, so they check what the code does with good, broken and repeated bad answers, and that no model is called when the plan doesn't allow it.

They don't measure how accurate a model's nutrition estimates are. Those are estimates, and nothing here is medical advice.

## Run it

You need Docker.

```bash
cd server
cp .env.example .env
# put a long random value in JWT_SECRET, for example from:
python3 -c "import secrets; print(secrets.token_urlsafe(48))"
docker compose up --build
```

The API is then at `http://localhost:8000`, with interactive docs at `/docs` and the MCP endpoint at `/mcp`. The server doesn't start without a `JWT_SECRET`. Keep it safe: unless you set `REMOTE_DB_ENCRYPTION_KEY`, it also protects the encrypted values in the database, such as two-step sign-in keys.

To use a local model, start Ollama with `docker compose --profile local-llm up --build` and pull the model once:

```bash
docker compose --profile local-llm exec llm ollama pull qwen2.5:3b
```

For the web apps you need Node 22:

```bash
cd console   # or admin
cp .env.example .env
npm ci
npm run dev
```

The console runs on port 5173 and the admin site on port 5174.

### Tests

```bash
cd server
uv venv --python 3.12 .venv && source .venv/bin/activate
uv pip install -e ".[dev]"
pytest
```

In `console/` or `admin/`: `npm test`.
