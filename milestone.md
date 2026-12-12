# Milestones

## Status legend

- [ ] pending
- [~] in progress
- [x] done
- [!] blocked

## Phase status

| Phase | Name | Status |
|---|---|---|
| P1 | Foundation | [~] implemented; Docker and Python 3.12 verification unavailable |
| P2 | Auth and tenancy | [ ] pending |
| P3 | Endpoints and events | [ ] pending |
| P4 | Delivery engine | [ ] pending |
| P5 | Reliability | [ ] pending |
| P6 | Logs and replay | [ ] pending |
| P7 | Hardening | [ ] pending |
| P8 | Observability and polish | [ ] pending |

## Phase task checklists

### P1 Foundation

- [x] Scaffold
- [x] Health endpoints
- [x] Config
- [x] DB/Alembic setup
- [x] Celery app
- [ ] Docker Compose (implemented, not verified: Docker is unavailable)
- [ ] Makefile (created, not executed in this environment)
- [x] Tests
- [x] README
- [x] AGENTS.md

### P2 Auth and tenancy

- [ ] User model
- [ ] Register/login with JWT
- [ ] API keys (hashed, shown once)
- [ ] Auth dependencies
- [ ] Tests

### P3 Endpoints and events

- [ ] Endpoint CRUD with generated secret and event filters
- [ ] Event ingestion
- [ ] Fan-out into pending deliveries
- [ ] Tenant isolation tests

### P4 Delivery engine

- [ ] Celery deliver task
- [ ] HMAC signing
- [ ] httpx POST with timeout
- [ ] Attempt logging
- [ ] Mock receiver tool
- [ ] Tests

### P5 Reliability

- [ ] Exponential backoff with jitter
- [ ] Maximum attempts
- [ ] Dead status
- [ ] Beat sweeper with SKIP LOCKED lease
- [ ] Crash-recovery tests

### P6 Logs and replay

- [ ] Delivery/attempt listing and filters
- [ ] Replay one
- [ ] Replay dead letters
- [ ] Replay event
- [ ] Tests

### P7 Hardening

- [ ] Idempotency keys
- [ ] Rate limiting
- [ ] SSRF protection
- [ ] Circuit breaker
- [ ] Secret rotation
- [ ] Tests

### P8 Observability and polish

- [ ] Structured logs
- [ ] Prometheus metrics
- [ ] Locust load test
- [ ] CI
- [ ] README diagram
- [ ] Final docs

## Completed features

Phase 1 foundation files, health routes, environment settings, empty SQLAlchemy metadata and Alembic wiring, and the `system.ping` task are implemented. Unit and HTTP-level checks and Ruff pass under Python 3.14.5. Python 3.12 and Docker are unavailable here, so those acceptance checks remain unverified.

## Tests and validation log

- `py -3.14 -m pytest` — passed, 9 tests (Python 3.14.5; target Python 3.12 not available) — 2026-12-12.
- `py -3.14 -m ruff check .` — passed, all checks passed — 2026-12-12.
- `py -3.14 -m alembic history` — passed, empty migration history loaded — 2026-12-12.
- `py -3.14 -c "from app.db.base import Base; from app.worker.tasks import system_ping; assert not Base.metadata.tables; assert system_ping() == 'pong'; print('metadata has no tables; system.ping returns pong')"` — passed — 2026-12-12.
- `docker --version; docker compose version` — not run successfully; Docker command is unavailable — 2026-12-12.
- Initial `python -m pytest` and `ruff check .` — could not run under the default Python 3.10 environment because dependencies/Ruff were absent. Dependencies were installed for Python 3.14 to run the validation above — 2026-12-12.

## Remaining tasks

- Verify `docker compose up --build` and service health in an environment with Docker.
- Run the test and lint commands under the specified Python 3.12 runtime.
- Execute Makefile targets in an environment with Make and Docker.

## Known issues

- Docker and Python 3.12 are unavailable in the current environment; the Compose acceptance path and exact target-runtime behavior are not verified.
