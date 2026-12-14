# Milestones

## Status legend

- [ ] pending
- [~] in progress
- [x] done
- [!] blocked
- [>] deferred outside the approved phase scope

## Phase status

| Phase | Name | Status |
|---|---|---|
| P1 | Foundation | [x] done |
| P2 | Auth and tenancy | [x] done |
| P3 | Endpoints and events | [x] done |
| P4 | Delivery engine | [x] done |
| P5 | Reliability | [x] done |
| P6 | Logs and replay | [x] done |
| P7 | Hardening | [x] done |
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

- [x] Exponential backoff with equal jitter, persisted retry due times, and automatic sweeper dispatch
- [x] Maximum attempts (8 total attempts enforced by delivery processing)
- [x] Dead status for permanent failures and exhausted retries
- [x] PostgreSQL sweeper with `SKIP LOCKED` leases and Celery Beat scheduling, verified with PostgreSQL and Docker
- [x] Expired-lease and publication recovery, including Redis outage and restart

#### Phase 5b — Retry policy and pure logic

- [x] Failure classification for approved retryable and permanent failures
- [x] Equal-jitter exponential delay calculation with injectable randomness and one-hour cap
- [x] Safe Retry-After parsing for delta-seconds and HTTP dates; apply only to HTTP 429
- [x] Pure retry decision for permanent failures and the eight-attempt limit
- [x] Comprehensive unit tests
- [x] Integrate policy with delivery processing (Phase 5c)

#### Phase 5c — Retry state transitions and claim fencing

- [x] Additive migration for retry time, lease expiration, lease token, dead status constraint, and due-time index
- [x] Backfill legacy pending/retrying rows as immediately eligible and succeeded rows as unscheduled
- [x] Persist retry due time and terminal outcomes using the Phase 5b policy
- [x] Fence attempt completion with the current, unexpired lease token
- [x] Add stable `X-Webhook-Delivery-Id` request header without changing signed body bytes
- [x] Test success, retryable/permanent outcomes, max attempts, duplicate tasks, numbering, and stale claim completion
- [x] Verify migration upgrade and downgrade on the empty dedicated test database
- [x] PostgreSQL sweeper and token-bearing task dispatch (Phase 5d)
- [x] Celery Beat periodic scheduling (Phase 5e)

#### Phase 5d — PostgreSQL delivery sweeper

- [x] Select due pending/retrying rows and expired leases using PostgreSQL time
- [x] Claim bounded batches with `FOR UPDATE SKIP LOCKED` and unique lease tokens
- [x] Commit claims before publishing `deliveries.deliver` tasks with lease tokens
- [x] Leave failed publications leased until expiry for later recovery; log only delivery ID and error type
- [x] Test due/future/active/expired rows, bounded batches, dispatch failure, crash after claim, and stale/duplicate task tokens
- [x] Test concurrent sweepers and locked rows using independent PostgreSQL sessions
- [x] Add Celery Beat schedule and service (Phase 5e)

#### Phase 5e - Celery Beat integration

- [x] Register the existing PostgreSQL sweeper every 10 seconds on the `webhooks` queue
- [x] Add a separate Beat Compose service with a persistent schedule volume and health check
- [x] Document Beat lifecycle, logs, single-instance requirement, and automatic retry verification
- [x] Test sweep task invocation and Beat schedule registration
- [x] Verify automatic retry dispatch in an isolated Docker smoke stack

#### Phase 5f - Final reliability verification

- [x] Verify 2xx success, transient retry then success, permanent failure, and eight-attempt exhaustion
- [x] Verify 429 Retry-After parsing and one-hour cap through the Docker mock receiver
- [x] Verify expired-lease recovery, stale-token fencing, in-flight duplicate rejection, and concurrent PostgreSQL sweepers
- [x] Verify Redis publication failure recovery after Redis restart and lease expiry
- [x] Verify API idempotency and tenant-isolated event fan-out; cross-tenant delivery GET/PATCH/DELETE return 404
- [x] Update README with policy, terminal states, Beat/sweeper roles, at-least-once semantics, and local checks
- [x] Run Python 3.12 PostgreSQL suite, Ruff, Alembic, Compose validation, Docker smoke, and diff checks

### P6 Logs and replay

- [x] Phase 6a: additive replay schema, delivery replay model, log indexes, and replay settings
- [x] Phase 6b: combined auth and tenant-scoped delivery logs API
- [x] Delivery/attempt listing, filters, detail, and keyset pagination
- [x] Read-time error redaction and explicit response allowlists
- [x] Python 3.12 API/auth, tenant isolation, pagination, lease masking, redaction, and EXPLAIN tests
- [x] Phase 6c: replay-aware delivery generations and worker fencing
- [x] Phase 6d: single delivery replay API with tenant ownership, idempotency, cooldown, replay limit, and rolling tenant quota
- [x] Atomic replay state/audit commit followed by safe best-effort Celery publication
- [x] JWT/API-key replay authentication, audit metadata, and explicit accepted response allowlist
- [x] Python 3.12 PostgreSQL replay endpoint tests and focused validation tests
- [x] Phase 6e: bulk and event-level delivery replay, PostgreSQL integration verification
- [x] Phase 6f: final hardening, documentation, and end-to-end verification

#### Phase 6a — Schema, models, and settings

Phase 6a is implemented and corrected. Revisions `20261212_05` and `20261212_06` add replay metadata/audit rows and tenant-scoped delivery/attempt log indexes. Corrective revision `20261212_07` adds the replay consistency check, completes replay audit columns, enforces tenant ownership with a composite delivery FK, adds the nullable API-key FK and partial idempotency index, and preserves the existing log indexes. Existing delivery rows keep their replay counters and timestamps; the existing replay `created_at` column is renamed to `requested_at`. Settings remain environment-backed with defaults of 60-second cooldown, 5 replays per delivery, tenant quota 20, and a 3600-second quota window. No Phase 6b routes, services, authentication, worker, bulk replay, or event replay behavior was added.

Validation: revision `20261212_07` upgraded and downgraded on the isolated PostgreSQL 16 `webhook_test` database, then was reapplied. Catalog inspection confirmed all replay columns, the `ON DELETE SET NULL` API-key FK, tenant composite `ON DELETE CASCADE` FK, replay consistency check, partial unique idempotency index, and preserved delivery/attempt history indexes. New integration coverage verified cross-tenant replay rejection, API-key deletion nullification, replay idempotency uniqueness, delivery cascade, and consistency-check enforcement. PostgreSQL `alembic check` reported no metadata drift. Python 3.12 full suite passed: 145 tests, 1 existing Starlette/httpx deprecation warning. Ruff check, repository formatting check, and `git diff --check` passed. Phase 6b remains pending.

#### Phase 6b — Authentication and delivery logs API

Added a combined JWT/API-key dependency for the three read routes. Ambiguous credentials return 400 before either credential is validated; missing and invalid credentials return 401. Delivery listing, detail, and oldest-first attempt history use tenant-scoped queries with explicit delivery/endpoint/event tenant equality. The list uses stable `(created_at DESC, id DESC)` cursor pagination and validates filters and timezone-aware date bounds. Live leases are computed with PostgreSQL time, and `next_attempt_at` is hidden during a live lease. Responses use dedicated allowlists; attempt error text is redacted at read time and capped at 200 characters. No replay behavior or worker changes were added.

Validation: Python 3.12 PostgreSQL suite passed: 178 tests, 1 existing Starlette/httpx deprecation warning. Tests cover both auth methods on all three routes, ambiguous-auth precedence and API-key `last_used_at`, revoked/inactive credentials, tenant isolation including inconsistent joined ownership, cursor ties and inserts between pages, filters and date edges, lease masking, attempt outcomes and replay generations, redaction, response keys/OpenAPI, and EXPLAIN plans using both tenant-time indexes. Ruff, formatting, Alembic metadata check, and `git diff --check` passed. Phase 6c replay operations remain pending.

#### Phase 6d — Single delivery replay API

Added `POST /v1/deliveries/{delivery_id}/replay` with combined JWT/API-key authentication, same-response 404 tenant isolation, trimmed reason and idempotency key validation, and an explicit 202 response. New `delivery_replays` rows capture the prior status, global attempt base, reason, auth method, and API-key ID. The write service locks the user then delivery, returns matching idempotent records before cooldown/quota checks, enforces eligible terminal statuses, PostgreSQL-time cooldown, per-delivery maximum, and tenant rolling quota, then updates delivery state and inserts the audit row in one transaction. The existing task is published only after commit; publication errors log only the delivery ID and error type and leave the replay pending for sweeper recovery. Existing worker generation fencing was preserved.

Validation: full Python 3.12 PostgreSQL test suite passed: 206 tests, 1 existing Starlette/httpx deprecation warning. New replay-specific PostgreSQL coverage passed: 8 tests for JWT/API-key audit metadata, idempotency and reason mismatch, eligibility, authentication conflicts, tenant isolation, publication failure durability, cooldown, maximum, and quota. Focused unit tests passed: 7 tests for reason/key normalization and response fields. Ruff check, Ruff format check, OpenAPI route presence, and `git diff --check` passed. No migration or dependency was needed. Phase 6f remains pending.

#### Phase 6e — Bulk and event-level delivery replay

Implemented `POST /v1/deliveries/replay` for up to 100 unique delivery IDs and `POST /v1/events/{event_id}/replay` for persisted event fan-out rows. Both return itemized accepted/rejected outcomes, reuse per-delivery idempotency, apply eligibility/cooldown/replay-limit/tenant-quota checks, and commit accepted delivery changes and audit rows together before best-effort task publication. Event replay is tenant-scoped and never creates deliveries or rematches endpoints. Added PostgreSQL integration coverage for partial success, duplicate/oversized batches, idempotency, publication failure, event replay scope, and cross-tenant event access. No schema migration or dependency change.

Verification: project Compose PostgreSQL 16.16 connected to the dedicated `webhook_test` database. Python 3.12 focused Phase 6c worker-fencing and Phase 6d/6e replay tests passed: 24 passed. Full Python 3.12 test suite passed: 209 passed, 0 failed, 0 skipped. Alembic `check` reported no new upgrade operations. Phase 6e is complete; Phase 6f remains pending.

#### Phase 6f — Final cleanup and local run preparation

Reworked the README for GitHub visitors and Windows 11 local setup, including the architecture, directory map, stack, environment and secret setup, Compose services, migrations, API startup, Swagger UI, test/lint commands, endpoints, and example requests. Added host-loopback port mappings for the Compose PostgreSQL and Redis services so local `.venv` processes can connect. Completed the replay settings in `.env.example` and passed them through to the Compose API. No dependencies or product behavior were added.

Verification: Python 3.12.10 full PostgreSQL suite passed: 209 passed, 0 failed, 0 skipped (one existing Starlette/httpx deprecation warning). Ruff check, Ruff formatting check (96 files), `git diff --check`, Compose configuration validation, OpenAPI generation (17 paths, 21 operations, all with summaries and responses), and Alembic `check` against the migrated dedicated `webhook_test` database all passed. `/docs` is enabled. `.env` remains ignored and untracked; it was not read or modified. The development `webhook` database remains at revision `20261212_03` and needs `alembic upgrade head` before local API use. Phase 6 is complete.

### P7 Hardening

- [x] Event-ingestion idempotency keys (implemented in Phase 3)
- [x] PostgreSQL-backed fixed-window rate limiting for login attempts and new event ingestion
- [x] SSRF protection: runtime DNS validation of every answer, numeric-IP connection pinning, and manually validated redirects
- [>] Circuit breaker — deferred outside the approved Phase 7 scope
- [>] Secret rotation — deferred outside the approved Phase 7 scope
- [x] SSRF resolver, fail-closed pinning, TLS identity, DNS-rebinding, redirect, and request-budget tests

#### Phase 7 SSRF protection

Added runtime URL/DNS validation immediately before each delivery. The resolver rejects localhost-style names, failed or empty lookups, and every non-public address class (including multicast and reserved ranges); mixed public/private answers fail closed. The custom httpcore network backend resolves again at socket creation, validates the complete answer set, and opens TCP to a numeric validated address while httpcore retains the original hostname for TLS SNI/certificate verification and HTTP Host. Delivery disables environment proxies and follows redirects manually, validating each target before sending. HMAC request bytes, retry policy, attempts, leases, and replay paths remain on the existing delivery flow.

httpcore remains a direct dependency because httpx's public Client/HTTPTransport API has no DNS pinning hook. Unsupported transport/pool configurations now fail closed, and the dependency ranges are narrowed to httpx 0.29.x and httpcore 1.0.x (starting at 1.0.9). Each delivery's HTTP/redirect chain has a 40-second budget capped further to stop five seconds before the 60-second lease deadline; bounded resolver workers ensure slow DNS lookups cannot silently outlast that request budget. Tests exercise numeric-IP TCP dialing, SNI, hostname certificate validation, Host, DNS rebinding, redirect behavior and cleanup, and the Phase 6 worker tests target `Client.send`.

SSRF verification (2026-12-14): Python 3.12.16 full suite against PostgreSQL 16 `webhook_test` passed: 262 passed, 0 failed, 0 skipped, with one existing Starlette/httpx deprecation warning. Selected Phase 6 PostgreSQL regressions passed separately: 66 passed, 0 skipped. Alembic current reported `20261212_07 (head)` and `alembic check` detected no new upgrade operations. Ruff check, Ruff format check (98 files), and `git diff --check` passed. The suite and Alembic check used the separate test database; the development database was not migrated.

#### Phase 7 PostgreSQL-backed rate limiting

Added atomic PostgreSQL fixed-window counters for login attempts by direct client IP and new event ingestion by authenticated user ID. Limits default to 10 login attempts and 120 new event requests per 60-second window, configurable through `LOGIN_RATE_LIMIT_REQUESTS`, `EVENT_RATE_LIMIT_REQUESTS`, and `RATE_LIMIT_WINDOW_SECONDS`. Matching event idempotency replays retain their existing response and do not consume a new-event allowance. HTTP 429 includes `Retry-After`; database failures fail closed with HTTP 503. Counter identities are SHA-256 hashed, and expired rows are opportunistically cleaned up. No forwarding headers are trusted.

The approved scope defers the circuit breaker and secret rotation. Delivery retry, lease, and recovery mechanisms already cover the portfolio reliability demonstration; a circuit breaker adds separate persistent operational state. Signing-secret rotation needs receiver coordination and a defined overlap policy, while encryption-key rotation requires versioned ciphertext and key migration. Neither is required for this approved Phase 7 scope.

Verification: Python 3.12 PostgreSQL full suite passed: 270 passed, 0 failed, 0 skipped, with one existing Starlette/httpx deprecation warning. Focused limiter/config tests passed: 10 passed. Alembic current is `20261214_09 (head)` and `alembic check` found no metadata drift against the dedicated `webhook_test` database. Ruff check and format check passed (103 files); Docker Compose configuration validation and `git diff --check` passed. The development database was not migrated. Phase 7 is complete within the approved scope; Phase 8 remains pending.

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

Phase 3 is complete. Tenant-scoped endpoints support CRUD, event subscriptions, deactivation, and one-time signing-secret disclosure. Endpoint secrets are encrypted at rest with AES-256-GCM under the dedicated `ENDPOINT_ENCRYPTION_KEY`; event ingestion validates bounded JSON payloads, persists idempotency fingerprints, and transactionally fans out pending delivery rows. The secret encryption key must be backed up: losing it makes existing endpoint secrets unrecoverable. Phase 7 later added runtime DNS validation and pinned connections for SSRF protection.

Phase 4 is complete. Newly committed delivery rows are dispatched to `webhooks`. The registered Celery task locks and claims only pending rows, signs the raw JSON body with the endpoint secret, streams the HTTP response without storing its body, and updates delivery status. Each request records a numbered `DeliveryAttempt`, HTTP status or safe network error category, start/completion timestamps, duration, and outcome. Duplicate task messages skip rows already claimed or completed. The opt-in mock receiver captures synthetic requests and supports configurable status codes and delays; it binds to loopback on the host by default. A final live smoke event reached Webhook.site and returned HTTP 200, with a persisted successful attempt. Retry scheduling and dead-letter transitions were added in Phase 5; DNS rebinding protection was added in Phase 7.

Phase 5c is implemented. Delivery processing applies the Phase 5b failure and retry policy, persists retry due times in PostgreSQL, marks permanent or exhausted failures `dead`, fences completion with a unique expiring lease token, and sends a stable `X-Webhook-Delivery-Id`. Migration `20261212_04` safely keeps existing statuses: pending/retrying rows are immediately eligible, succeeded rows have no scheduled retry, and all leases start empty. Stop Phase 4 workers before applying the migration so old unfenced workers cannot finalize in-flight requests.

Phase 5d is implemented. The PostgreSQL sweeper selects due pending/retrying deliveries with expired or absent leases using database time and `FOR UPDATE SKIP LOCKED`. It commits a fresh lease before publishing the existing `deliveries.deliver` task with that token. Workers validate and rotate the token before sending, preventing duplicate copies from sending. Redis publication failures leave the row recoverable at lease expiry.

Phase 5e is implemented and verified. Celery Beat publishes the existing `deliveries.sweep` task every 10 seconds to `webhooks`; the task calls the PostgreSQL sweeper and logs only dispatch counts. Compose runs Beat as a separate service with a persistent schedule file volume. Run one Beat instance per deployment. If Beat or Redis is unavailable, PostgreSQL retains delivery state and a later sweep recovers due or expired-lease rows. The isolated Docker smoke test observed a 503 delivery retry and a second attempt dispatched automatically by Beat without manually invoking the sweeper.

Phase 5f is complete. PostgreSQL integration/concurrency tests and isolated Docker receiver tests verified the delivery lifecycle, retry cap, fencing, duplicate rejection, idempotency, tenant-scoped fan-out, and Redis outage recovery. README now documents failure classification, delays, attempt limits, `dead` transitions, the PostgreSQL sweeper and Beat, at-least-once semantics, receiver deduplication, and local checks. Phase 5 is complete; Phase 6 remains pending.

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

## Phase 5b retry policy validation log

- `py -3.14 -m pytest tests/unit/test_retry_policy.py` — passed, 45 tests — 2026-12-12.
- `py -3.14 -m pytest` — passed, 99 tests; 23 PostgreSQL integration tests skipped because `TEST_DATABASE_URL` was not set — 2026-12-12.
- `py -3.14 -m ruff check .` — passed, all checks passed — 2026-12-12.
- `py -3.14 -m ruff format --check .` — passed, 77 files already formatted — 2026-12-12.
- `git diff --check` — passed — 2026-12-12.
- Python 3.12 validation — not run; Python 3.12 is not installed in this environment. The available Python runtime used for checks was 3.14.5 — 2026-12-12.

## Phase 5c delivery transition validation log

- Disposable Python 3.12.16 Compose test container against `webhook_test`: `python -m pytest -q -p no:cacheprovider` — passed, 127 tests, no skips — 2026-12-12.
- `docker compose run ... python -m alembic downgrade 20261212_03` — passed on the empty dedicated `webhook_test` database — 2026-12-12.
- `docker compose run ... python -m alembic upgrade head` — passed; database returned to revision `20261212_04` — 2026-12-12.
- `docker compose run ... python -m alembic check` — passed; no new upgrade operations detected — 2026-12-12.
- `py -3.14 -m ruff check .` — passed, all checks passed — 2026-12-12.
- `py -3.14 -m ruff format --check .` — passed, 78 files already formatted — 2026-12-12.
- `git diff --check` — passed; only line-ending conversion warnings reported — 2026-12-12.
- Initial disposable container invocation using the `pytest` executable — failed because the non-root user script directory was not on `PATH`; rerun with `python -m pytest` passed as recorded above — 2026-12-12.

## Phase 5d PostgreSQL sweeper validation log

- Python 3.12.16 disposable Compose container against `webhook_test`: focused delivery/sweeper integration tests — passed, 29 tests — 2026-12-12.
- Python 3.12.16 disposable Compose container against `webhook_test`: `python -m pytest -q -p no:cacheprovider` — passed, 140 tests, no skips — 2026-12-12.
- PostgreSQL independent-session concurrency tests — passed; two simultaneous sweepers claimed 12 unique rows, and a separately locked row was skipped then claimed after unlock — 2026-12-12.
- `docker compose run ... python -m alembic check` — passed; no new upgrade operations detected — 2026-12-12.
- `py -3.14 -m ruff check .` — passed, all checks passed — 2026-12-12.
- `py -3.14 -m ruff format --check .` — passed, 80 files already formatted — 2026-12-12.
- `git diff --check` — passed; Git reported only its LF-to-CRLF working-copy notices — 2026-12-12.
- Initial integration runs exposed and fixed test/setup issues: DB-side due-time comparison now uses the server default, committed concurrency fixtures flush referenced rows in FK order, and safe-log assertions mock the logger directly — 2026-12-12.

## Phase 5e Celery Beat validation log

- `py -3.14 -m pytest tests/unit/test_tasks.py` - passed, 7 tests - 2026-12-12.
- Python 3.12.16 disposable Compose container against `webhook_test`: `python -m pytest -q -p no:cacheprovider` - passed, 141 tests, no skips - 2026-12-12.
- `py -3.14 -m ruff check .` - passed, all checks passed - 2026-12-12.
- `py -3.14 -m ruff format --check .` - passed, all 80 files formatted - 2026-12-12.
- `docker compose config --quiet` and `docker compose config --services` - passed; API, worker, beat, PostgreSQL, and Redis services were listed - 2026-12-12.
- Isolated Docker smoke stack: API, worker, Beat, PostgreSQL, Redis, and mock receiver reached healthy/running status; migrations upgraded through `20261212_04` - 2026-12-12.
- Automatic retry smoke: event delivery received HTTP 503, persisted retry state, and Beat later caused sweep dispatch of attempt 2 (also HTTP 503) without manual sweeper invocation; DB status was retrying with two attempt rows. Beat logs showed scheduled `deliveries.sweep` sends every 10 seconds and the worker reported `claimed=1 dispatched=1 failed=0` - 2026-12-12.
- `docker compose -p phase5e-smoke run --rm --no-deps api alembic check` - passed; no new upgrade operations detected - 2026-12-12.
- `git diff --check` - passed after milestone update; Git emitted only LF-to-CRLF working-copy notices - 2026-12-12.

## Phase 5f reliability validation log

Docker end-to-end scenarios used the isolated `phase5f-smoke` Compose project, its PostgreSQL 16 database, Celery worker/Beat, and the Docker mock receiver. Test users, payloads, and signing secrets were kept out of displayed output. Delivery UUIDs were redacted from log excerpts.

| Scenario | Expected result | Verified result and safe evidence |
|---|---|---|
| Initial HTTP 2xx | `succeeded`, one attempt | Docker mock returned 200; PostgreSQL `succeeded|1`; worker logged `status_code=200 delivery_status=succeeded`. |
| Transient failure then recovery | 503 retry, then 200 success | PostgreSQL moved from `retrying|1` to `succeeded|2`; Beat sent `deliveries.sweep`, worker logged `claimed=1 dispatched=1 failed=0`, then HTTP 200 succeeded. |
| Permanent failure | 422 becomes `dead`, no retry | Docker mock returned 422; PostgreSQL `dead|1`; worker logged `status_code=422 delivery_status=dead`. |
| Retry exhaustion | Exactly 8 total attempts, then `dead` | Eight actual 503 HTTP requests through worker/Beat; only the isolated test row's `next_attempt_at` was advanced between attempts to avoid waiting through production delays. PostgreSQL `dead|8`; final worker result was HTTP 503 and `dead`. |
| HTTP 429 `Retry-After` cap | 7200-second header capped at 3600 seconds | Docker mock probe returned 429 and `Retry-After: 7200`; delivery persisted `retrying`, one attempt, with `next_attempt_at` 3600 seconds ahead. Worker logged HTTP 429 and `retrying`. |
| Expired lease recovery | New claim after an abandoned/expired lease | PostgreSQL test `test_process_crash_after_claim_is_recovered_after_lease_expiry` replaced the old token with a fresh claim; the Redis outage smoke also recovered the failed-publication lease and delivered successfully once Redis returned. |
| Stale completion | Old token cannot overwrite current state | PostgreSQL test replaced the token during the HTTP response; delivery stayed `retrying` under the new token and the recorded result was `stale_worker` (one attempt record). |
| Duplicate task while request is active | One HTTP request; duplicate is rejected | Strengthened PostgreSQL test invoked the duplicate from inside the first request; duplicate returned `stale`, receiver call count and attempt count were both 1. |
| Concurrent sweepers | No same active row claimed twice | Two independent PostgreSQL sessions claimed 12 rows with 12 distinct IDs and lease tokens; no delivery attempts are created by claiming alone. |
| Redis unavailable during publication | Lease remains recoverable and later dispatch succeeds | With Redis stopped, sweeper output was `claimed=1 dispatched=0 failed=1`; row was `retrying`, active lease, zero attempts. After Redis restarted and the lease expired, Beat recovered it; PostgreSQL showed `succeeded`, one attempt. Worker-side safe log showed only `error_type=OperationalError` for the failed publication. |
| API idempotency | Duplicate key/payload returns same event and no duplicate fan-out | PostgreSQL API test returned 200 with the original event and one delivery; mismatched content returned 409. |
| Tenant isolation | Cross-tenant data access/mutation is unavailable | PostgreSQL test verified each tenant's event fans out only to that tenant's delivery row; cross-tenant delivery GET/PATCH/DELETE requests returned 404. This phase exposes no delivery listing or replay API. |

- Final Python 3.12.16 disposable Compose run against `webhook_test`: `python -m pytest -q -p no:cacheprovider` - passed, 143 tests, no skips - 2026-12-12.
- Strengthened in-flight duplicate integration test - passed against PostgreSQL; one HTTP request and one attempt record - 2026-12-12.
- `py -3.14 -m pytest tests/unit/test_mock_receiver.py` - passed, 5 tests - 2026-12-12.
- Mock receiver inspection found and fixed the CLI dropping `--retry-after`; regression tests verify option forwarding and an actual HTTP 429 response header - 2026-12-12.
- `py -3.14 -m ruff check .` - passed, all checks passed - 2026-12-12.
- `py -3.14 -m ruff format --check .` - passed, all 80 files formatted - 2026-12-12.
- `docker compose -p phase5f-smoke --profile dev config --quiet` - passed - 2026-12-12.
- `docker compose -p phase5f-smoke run ... api alembic check` - passed against `webhook_test`; no new upgrade operations detected - 2026-12-12.
- Isolated Docker stack - API, worker, Beat, PostgreSQL, Redis, and mock receiver ran; Redis stop/start recovery succeeded and services returned healthy - 2026-12-12.
- Worker/Beat logs - confirmed 200 success, 503 retry and terminal exhaustion, 422 dead, 429 retry, periodic sweep sends, and successful recovery. Filtered output contained statuses/counts only; delivery IDs were redacted - 2026-12-12.
- Initial Alembic check before the test fixture upgraded `webhook_test` reported `Target database is not up to date`; after the fixture applied revisions through `20261212_04`, rerun passed with no new upgrade operations - 2026-12-12.
- `git diff --check` - passed; only Git LF-to-CRLF working-copy notices - 2026-12-12.
- Disposable test-container setup emitted script-directory PATH warnings and a pip upgrade notice; tests ran via `python -m pytest`. Pytest emitted one existing Starlette/httpx deprecation warning. No tests were skipped - 2026-12-12.

## Remaining tasks

- Phase 7 is complete within the approved scope. The circuit breaker and secret rotation are deferred; Phase 8 remains pending.

## Known issues

- Starlette emits a deprecation warning for its TestClient integration with `httpx`; tests pass and the project retains its specified `httpx` dependency.
- DNS-pinned delivery supports the constrained httpx/httpcore transport versions documented above; unsupported transport internals fail closed. DNS lookups that continue past their request timeout can occupy a bounded resolver worker until they return. The circuit breaker and secret rotation are deferred outside the approved Phase 7 scope.
- Losing `ENDPOINT_ENCRYPTION_KEY` prevents decryption of existing endpoint signing secrets; keep a recoverable secret-manager backup.
- The development `webhook` database is at migration revision `20261212_03`; run `python -m alembic upgrade head` before starting the local API. The separate `webhook_test` database is current and passed Alembic metadata consistency verification.
