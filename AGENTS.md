# Engineering guide

## Stack

Use Python 3.12, FastAPI, Pydantic v2 with pydantic-settings, SQLAlchemy 2.0 synchronous with psycopg 3, Alembic, PostgreSQL 16, Redis 7, Celery (Redis broker and beat for scheduled tasks), httpx, PyJWT, argon2-cffi, pytest, pytest-cov, respx, and Ruff. Dependencies belong in `pyproject.toml`; do not substitute or add dependencies without an explicit project need.

## Architecture rules

- PostgreSQL is the source of truth. Redis/Celery is transport only. A periodic sweeper in a later phase recovers lost tasks from the database.
- Track retries in application code, with one database row per attempt. Do not use Celery autoretry.
- The dead-letter queue is a delivery status (`dead`), not a separate table.
- Delivery statuses are `pending`, `retrying`, `succeeded`, and `dead`.
- Scope all tenant data by `user_id`.
- Layer routes -> services -> models. Routes contain no business logic.
- Read configuration only from environment variables through pydantic-settings.
- All timestamps are timezone-aware UTC. Primary keys are UUIDs.
- Later-phase webhook signature header: `X-Webhook-Signature: t=<unix>,v1=<hmac_sha256(secret, "<t>.<raw_body>")>`.

## Working rules

- Work on one phase at a time; read `milestone.md` and `AGENTS.md` first.
- Create real files, not snippets. Preserve existing working code.
- Avoid unnecessary dependencies and overengineering.
- Run tests and lint, fix failures, and only then report success.
- Update `milestone.md` at the end of every phase before stopping.
- Never mark a task done unless it is implemented and verified by a command actually run. If something cannot be run (for example Docker is unavailable), mark it “implemented, not verified” and say so plainly.
- End each phase with a short summary: what was built, how to run it, how to test it, and what is next.
