# Milestones

## Status legend

- [ ] pending
- [~] in progress
- [x] done
- [!] blocked

## Phase status

| Phase | Name | Status |
|---|---|---|
| P1 | Foundation | [x] done |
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
- [x] Docker Compose (rebuilt; all four services healthy; readiness returned 200)
- [x] Makefile (all required target declarations verified; relevant test/lint/Compose commands run directly)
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

Phase 1 is complete. Runtime dependencies now explicitly include `packaging` (`>=23.2,<27.0`), and the Redis client constraint is compatible with the selected Kombu Redis transport (`redis>=6.1,<7.0`). The Docker rebuild succeeded for both API and worker images. PostgreSQL, Redis, API, and worker all reached healthy status; the worker log reports ready, and `/health/ready` returned HTTP 200. The test suite and Ruff both pass under Python 3.12.

## Tests and validation log

- Earlier Phase 1 baseline: `py -3.14 -m pytest` — passed, 9 tests under Python 3.14.5 before Python 3.12 container verification was available — 2026-12-12.
- Earlier Phase 1 baseline: `py -3.14 -m ruff check .` — passed, all checks passed — 2026-12-12.
- `py -3.14 -m pip install -e ".[dev]" --ignore-requires-python --no-deps` — passed; refreshed editable metadata from the updated project configuration (not an image rebuild) — 2026-12-12.
- `py -3.14 -c "from importlib.metadata import requires; import packaging; reqs = requires('webhook-platform') or []; match = next(x for x in reqs if x.lower().startswith('packaging')); print(match); print('packaging import:', packaging.__version__)"` — passed; metadata includes `packaging<27.0,>=23.2`, installed local import reports 26.4 — 2026-12-12.
- `docker compose config --quiet` — passed; Compose configuration parsed. Docker CLI emitted a warning that the user's Docker config file is inaccessible — 2026-12-12.
- `docker compose up --build -d` — first rebuild installed `packaging` and exposed the incompatible `redis<6.0` pin (`kombu` requires redis-py >=6.1); subsequent rebuild after the Redis constraint update succeeded for both images — 2026-12-12.
- `docker compose ps` — passed; API, worker, PostgreSQL, and Redis all reported healthy — 2026-12-12.
- `docker compose logs --tail=40 worker` — passed; Celery connected to Redis and reported `ready` — 2026-12-12.
- `docker compose exec -T worker python -c "import packaging, redis, kombu; print('packaging', packaging.__version__); print('redis-py', redis.__version__); print('kombu', kombu.__version__)"` — passed; packaging 26.3, redis-py 6.4.0, Kombu 5.7.0 — 2026-12-12.
- `Invoke-WebRequest -UseBasicParsing http://localhost:8000/health/ready` — passed; HTTP 200 with `{"status":"ready"}` — 2026-12-12.
- `docker run --rm --mount "type=bind,source=<workspace>,target=/app" --workdir /app python:3.12-slim sh -c 'pip install --no-cache-dir -e ".[dev]" && pytest && ruff check .'` — passed under Python 3.12.16; 9 tests passed and Ruff reported all checks passed — 2026-12-12.
- PowerShell check of Makefile target declarations — passed; `up`, `down`, `logs`, `test`, `lint`, `format`, and `migrate` are present — 2026-12-12.
- `py -3.14 -m alembic history` — passed, empty migration history loaded — 2026-12-12.
- `py -3.14 -c "from app.db.base import Base; from app.worker.tasks import system_ping; assert not Base.metadata.tables; assert system_ping() == 'pong'; print('metadata has no tables; system.ping returns pong')"` — passed — 2026-12-12.
- Earlier Phase 1 baseline: Docker Engine access was initially denied; elevated access later succeeded, as recorded above — 2026-12-12.
- Initial `python -m pytest` and `ruff check .` — could not run under the default Python 3.10 environment because dependencies/Ruff were absent. Dependencies were installed for Python 3.14 to run the validation above — 2026-12-12.

## Remaining tasks

- Phase 2 is next; no Phase 2 work has started.

## Known issues

- The GNU Make executable is unavailable in this shell, so targets were checked in the file and the relevant underlying commands were run directly.
