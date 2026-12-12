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
| P2 | Auth and tenancy | [x] done |
| P3 | Endpoints and events | [x] done |
| P4 | Delivery engine | [x] done |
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

- [x] User model
- [x] Register/login with JWT
- [x] API keys (hashed, shown once)
- [x] Auth dependencies
- [x] Tests

### P3 Endpoints and events

- [x] Endpoint CRUD with one-time secret disclosure and event filters
- [x] Event ingestion with bounded JSON payloads
- [x] Atomic fan-out into pending deliveries
- [x] Persistent tenant-scoped idempotency and mismatch handling
- [x] Tenant isolation and concurrency tests

### P4 Delivery engine

- [x] Celery `deliveries.deliver` task registered and routed to `webhooks`
- [x] HMAC signing
- [x] httpx POST with a 10-second timeout
- [x] Attempt logging (one database row per attempt)
- [x] Mock receiver tool
- [x] Tests for task registration, queue routing, signed POST, and event dispatch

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

- [x] Event-ingestion idempotency keys (implemented in Phase 3)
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

Phase 1 verified commit: `66438795a02ab21af2806b502ae83d95d863f8e8`.

Phase 2 is complete. Users register and authenticate with Argon2 passwords and HS256 JWTs. API keys are tenant-scoped, SHA-256 hashed, returned only at creation, and revocable. The user and API-key schema is managed by Alembic. Password/JWT/API-key protections, tenant isolation, migrations, and Docker smoke requests were verified.

Phase 3 is complete. Tenant-scoped endpoints support CRUD, event subscriptions, deactivation, and one-time signing-secret disclosure. Endpoint secrets are encrypted at rest with AES-256-GCM under the dedicated `ENDPOINT_ENCRYPTION_KEY`; event ingestion validates bounded JSON payloads, persists idempotency fingerprints, and transactionally fans out pending delivery rows. The secret encryption key must be backed up: losing it makes existing endpoint secrets unrecoverable. URL checks reject local hostnames and non-public literal IPs, but DNS rebinding and advanced SSRF defenses remain Phase 7 work.

Phase 4 is complete. Newly committed delivery rows are dispatched to `webhooks`. The registered Celery task locks and claims only pending rows, signs the raw JSON body with the endpoint secret, streams the HTTP response without storing its body, and updates delivery status. Each request records a numbered `DeliveryAttempt`, HTTP status or safe network error category, start/completion timestamps, duration, and outcome. Duplicate task messages skip rows already claimed or completed. The opt-in mock receiver captures synthetic requests and supports configurable status codes and delays; it binds to loopback on the host by default. A final live smoke event reached Webhook.site and returned HTTP 200, with a persisted successful attempt. Retry scheduling and dead-letter transitions remain Phase 5 work; full DNS rebinding protection remains Phase 7 work.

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

## Phase 2 validation log

- `docker compose up --build -d` — passed; Phase 2 API and worker images rebuilt — 2026-12-12.
- `docker compose exec -T -e DATABASE_URL=postgresql+psycopg://webhook:webhook@postgres:5432/webhook_test api alembic upgrade head` — passed against `webhook_test` — 2026-12-12.
- `docker compose exec -T -e DATABASE_URL=postgresql+psycopg://webhook:webhook@postgres:5432/webhook_test api alembic downgrade base` — passed against the isolated test database — 2026-12-12.
- `docker compose exec -T -e DATABASE_URL=postgresql+psycopg://webhook:webhook@postgres:5432/webhook_test api alembic upgrade head` — passed after downgrade — 2026-12-12.
- `docker compose exec -T -e DATABASE_URL=postgresql+psycopg://webhook:webhook@postgres:5432/webhook_test api alembic check` — passed; no new upgrade operations detected — 2026-12-12.
- `docker compose exec -T api alembic upgrade head` — passed; applied the additive Phase 2 schema migration to the configured development database — 2026-12-12.
- Python 3.12.16 disposable test container with `TEST_DATABASE_URL=.../webhook_test`: `pytest --cov=app --cov-report=term-missing -p no:cacheprovider` — passed, 43 tests, 96% total coverage — 2026-12-12.
- `py -3.14 -m ruff check .` — passed; all checks passed — 2026-12-12.
- `py -3.14 -m ruff format --check .` — passed; 53 files already formatted — 2026-12-12.
- `curl.exe` smoke flow against a temporary API bound to `webhook_test` — register 201, login 200, `/me` 200, create key 201, list 200, key whoami 200, revoke 204, revoked key 401. JWT and raw key were redacted from displayed responses — 2026-12-12.
- `docker compose ps` — passed; API, worker, PostgreSQL, and Redis were healthy — 2026-12-12.

## Phase 3 validation log

- `docker compose up --build -d` — passed; API and worker images rebuilt with the AES-GCM dependency — 2026-12-12.
- `docker compose up -d` with a locally generated persistent `ENDPOINT_ENCRYPTION_KEY` in ignored `.env` — passed; API, worker, PostgreSQL, and Redis reached healthy status — 2026-12-12.
- `Invoke-WebRequest -UseBasicParsing http://localhost:8000/health/ready` — passed; HTTP 200 — 2026-12-12.
- `docker compose exec -T -e DATABASE_URL=postgresql+psycopg://webhook:webhook@postgres:5432/webhook_test api alembic upgrade head` — passed against the dedicated test database — 2026-12-12.
- `docker compose exec -T -e DATABASE_URL=postgresql+psycopg://webhook:webhook@postgres:5432/webhook_test api alembic check` — passed; no new upgrade operations detected — 2026-12-12.
- Disposable Python 3.12.16 container with `TEST_DATABASE_URL` pointed at `webhook_test`: `pytest -p no:cacheprovider` — passed, 63 tests including endpoint encryption-at-rest, secret disclosure, tenant isolation, fan-out, idempotency mismatch, concurrent requests, and transaction rollback — 2026-12-12.
- `py -3.14 -m ruff check .` — passed; all checks passed — 2026-12-12.
- `py -3.14 -m ruff format --check .` — passed; all 67 files formatted — 2026-12-12.
- `git diff --check` — passed; no whitespace errors — 2026-12-12.

## Phase 4 delivery verification log

- `docker compose up -d --build api worker` — passed; both images rebuilt and restarted — 2026-12-12.
- `docker compose exec -T -e DATABASE_URL=postgresql+psycopg://webhook:webhook@postgres:5432/webhook_test api alembic upgrade head` — passed; applied additive `20261212_03_delivery_attempts` migration to the dedicated test database — 2026-12-12.
- `docker compose exec -T -e DATABASE_URL=postgresql+psycopg://webhook:webhook@postgres:5432/webhook_test api alembic check` — passed; no schema drift — 2026-12-12.
- `docker compose exec -T api alembic upgrade head` — passed; applied additive attempt table migration to the configured development database — 2026-12-12.
- `docker compose ps` — passed; API, worker, PostgreSQL, and Redis healthy — 2026-12-12.
- `docker compose exec -T worker celery -A app.worker.celery_app:celery_app inspect registered` — passed; `deliveries.deliver` and `system.ping` registered — 2026-12-12.
- Worker startup logs — passed; worker subscribed to `webhooks` and reported ready — 2026-12-12.
- Local API smoke flow — registration 201, login 200, endpoint creation 201, fresh event acceptance 202 with one pending delivery; credentials and signing secret were not printed — 2026-12-12.
- Worker log — passed; POST to Webhook.site received HTTP 200 and task completed `succeeded` — 2026-12-12.
- PostgreSQL status check — passed; smoke delivery row is `succeeded` — 2026-12-12.
- Python 3.12.16 disposable container on Compose network: `pytest -p no:cacheprovider` — passed, 77 tests — 2026-12-12.
- Python 3.12.16 disposable container: `ruff check .` — passed — 2026-12-12.
- Python 3.12.16 disposable container: `ruff format --check .` — passed, 75 files formatted — 2026-12-12.
- `docker compose --profile dev up -d mock-receiver` and POST/GET smoke from worker — passed; receiver returned HTTP 200 and exposed captured synthetic request details at `/requests`; host binding was `127.0.0.1` — 2026-12-12.
- Final live API event — accepted with one pending delivery; worker POST to Webhook.site returned HTTP 200, delivery status `succeeded`, and database recorded attempt 1 with response status 200 and duration — 2026-12-12.

## Remaining tasks

- Phase 5 is next: implement application-managed exponential backoff, attempt limits, dead status, and the database sweeper.

## Known issues

- Starlette emits a deprecation warning for its TestClient integration with `httpx`; tests pass and the project retains its specified `httpx` dependency.
- Endpoint URL validation does not resolve DNS or prevent DNS rebinding; complete SSRF protection remains in Phase 7.
- Losing `ENDPOINT_ENCRYPTION_KEY` prevents decryption of existing endpoint signing secrets; keep a recoverable secret-manager backup.
