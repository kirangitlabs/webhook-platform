# Webhook Platform

A production-oriented foundation for a reliable, multi-tenant webhook delivery API. Phase 1 provides health checks, configuration, PostgreSQL/Alembic wiring, and a Redis-backed Celery worker.

## Stack

Python 3.12, FastAPI, Pydantic v2, SQLAlchemy 2, PostgreSQL 16, Redis 7, Celery, Alembic, pytest, and Ruff.

## Run

Copy `.env.example` to `.env`, then run `docker compose up --build`. The API listens on port 8000. `/health` checks liveness; `/health/ready` checks PostgreSQL and Redis. Run `make migrate` when database migrations are added.

## Validate

Install with `pip install -e ".[dev]"`; run `pytest` and `ruff check .`.
