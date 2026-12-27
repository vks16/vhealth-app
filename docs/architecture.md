# Architecture

```
Apps and web clients          The user's own AI agent
        |                               |
        | REST (/api/v1)                | MCP (/mcp)
        v                               v
+-----------------------------------------------------+
| FastAPI app                                         |
| routes -> services -> SQLAlchemy models             |
+-----------------------------------------------------+
        |                    |                  |
        v                    v                  v
 platform database    an organization's    OpenAI-compatible
 (Postgres, SQLite)   own database         model (LLM_BASE_URL)

Background worker: emails, renewals, expiries, invoices
```

## Server layout

| Folder in `server/app/` | What is in it |
|---|---|
| `api/` | Routes, sign-in pages and the dependencies that check tokens, scopes and roles |
| `mcp/` | The MCP endpoint and its tools |
| `services/` | Business logic, one module per area |
| `models/`, `schemas/` | Database tables, and the request and response models |
| `payments/` | Payment methods as plugins (UPI, PayPal, Razorpay) |
| `core/`, `db/` | Settings, security helpers, limits and database sessions |
| `worker.py` | Background jobs, each guarded by a database lock |

## Two kinds of data

Accounts, plans, usage and billing always live in the platform database. Health data (meals, exercises, body metrics, habits and the nutrition profile) lives there too by default. An organization can instead have its own database for the data written through its apps. Its address is stored encrypted and checked, so that it can't point at a private network.

## One schema for SQLite and PostgreSQL

- Only column types that both support, with CHECK constraints in place of database enums.
- All times are stored in UTC. The dashboard groups them by the user's time zone in Python, so both databases give the same result.
- Every schema change is an Alembic migration. One test upgrades a populated older database to the newest version and back.

## Tokens

- People sign in with an email and password, or with Google. Passwords are hashed with Argon2, and refresh tokens change on every use.
- Every way of signing in asks for the two-step code when the account has it on, and all of them share one limit on attempts, per address and per account.
- Two-step sign-in keys are encrypted before they are saved, and backup codes are stored only as hashes.
- Personal access tokens and OAuth tokens only reach routes that declare a scope, and only with that scope.
- Third-party apps use the authorization code flow with PKCE, and the user sees which scopes an app asks for.
