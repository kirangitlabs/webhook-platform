# Webhook Platform

[![CI](https://github.com/kirangitlabs/webhook-platform/actions/workflows/ci.yml/badge.svg)](https://github.com/kirangitlabs/webhook-platform/actions/workflows/ci.yml)

Webhook Platform is a multi-tenant API for accepting application events and delivering them to subscribed HTTP endpoints. It records events, delivery attempts, and replay history in PostgreSQL so work can be retried and inspected when a receiver is unavailable.

## The problem

Applications often notify other systems with a direct HTTP request. When a receiver is down, that request can fail; without durable state, retries and investigation can lose events or create duplicates. This project demonstrates an API that tracks delivery work and its outcomes across those failures.

## Engineering highlights

- Tenant-scoped authentication and data access, with JWTs, Argon2 password hashes, and revocable API keys.
- Atomic event ingestion and endpoint fan-out, with tenant-scoped idempotency.
- PostgreSQL-backed delivery attempts, bounded retries, leases, recovery sweeps, and audited replay.
- Signed outbound requests, encrypted endpoint secrets, SSRF defenses, and redacted delivery history.
- A clear separation between API services, PostgreSQL durable state, and Redis/Celery task transport.

## Technology stack

Python 3.12, FastAPI, Pydantic v2, SQLAlchemy 2, psycopg 3, PostgreSQL 16, Alembic, Celery, Redis 7, httpx, PyJWT, argon2-cffi, pytest, respx, Ruff, and Docker Compose.

This is a portfolio and learning project. It is not production-ready and makes no production-readiness claim.

## How the platform handles delivery

Applications often need to notify other systems when something happens. A direct HTTP call can fail when a receiver is unavailable, and repeating calls without tracking can lose events or create duplicates.

Webhook Platform stores each accepted event and its destination deliveries in PostgreSQL, then dispatches delivery IDs to Celery workers. Attempts and retry times are persisted. A periodic database sweeper recovers work if queue publication or a worker is interrupted. Receivers get a stable delivery ID so they can deduplicate at-least-once requests.

## Features

- User registration and login, short-lived JWTs, Argon2 password hashes, and revocable API keys whose raw values are returned only once.
- Tenant-scoped endpoint management and event ingestion, persistent idempotency keys, and atomic event-to-endpoint fan-out.
- HMAC-signed webhook requests and endpoint signing secrets encrypted at rest.
- Celery workers, PostgreSQL leases and fencing, delivery-attempt records, bounded retries, and scheduled recovery.
- Tenant-scoped delivery history, filters, keyset pagination, safe error redaction, and audited single, bulk, and event-level replay.
- PostgreSQL-backed fixed-window rate limits for login and new event ingestion.
- SSRF defenses for webhook destinations, including DNS validation and address pinning.
- Liveness and PostgreSQL/Redis readiness endpoints.
- GitHub Actions CI for lint, format, and the full test suite.

## Architecture overview

FastAPI routes validate input and delegate to services. PostgreSQL stores application and delivery state. Redis carries Celery messages; it is not the source of truth and Celery results are not stored.

```mermaid
flowchart LR
    client[API client] -->|Authenticated request| api[FastAPI routes]
    api --> services[Application services]
    services -->|Events, deliveries, attempts, audit| postgres[(PostgreSQL)]
    services -.->|Delivery IDs| redis[(Redis broker)]
    beat[Celery Beat] -->|Sweep task every 10 seconds| redis
    redis --> worker[Celery worker]
    worker -->|Claims, attempts, outcomes| postgres
    worker -->|Signed HTTP request| receiver[Webhook receiver]
```

See [Architecture documentation](docs/architecture.md) for component responsibilities, detailed flows, and design decisions. For a step-by-step Windows walkthrough, see the [demo guide](docs/demo-guide.md).

## Demo walkthrough

The [Windows demo guide](docs/demo-guide.md) walks through the complete flow using PowerShell and a publicly reachable receiver you control:

1. Register a user and log in to obtain a short-lived JWT.
2. Register an endpoint subscribed to an event type and securely retain its one-time signing secret if needed.
3. Submit a matching event; the API stores it and creates delivery work.
4. Celery workers deliver the signed request asynchronously, with PostgreSQL keeping delivery state.
5. Inspect delivery history and per-attempt results after a receiver returns a retryable failure.
6. Replay an eligible failed delivery after the receiver recovers, then confirm its successful outcome in the history.

The demo guide covers setup, PowerShell commands, and expected responses. It does not depend on a fabricated hosted demo URL.

## Screenshots / Demo Preview

Screenshots from the end-to-end API walkthrough:

| Preview | Screenshot |
|---|---|
| **API documentation** — Swagger UI | ![Swagger UI API documentation](docs/screenshots/01-swagger-api.png) |
| **Authentication** — Protected `/me` endpoint | ![Authentication and protected me endpoint](docs/screenshots/02-authentication.png) |
| **Endpoint registration** — Register a webhook destination | ![Webhook endpoint registration](docs/screenshots/03-endpoint-registration.png) |
| **Event ingestion** — Event accepted by the API | ![Event ingestion response](docs/screenshots/04-event-ingestion.png) |
| **Delivery status** — Delivery outcome and history | ![Delivery status and history](docs/screenshots/05-delivery-status.png) |
| **Replay history** — Delivery attempts and replay | ![Delivery attempts and replay history](docs/screenshots/06-replay-history.png) |
| **Webhook receiver** — Received webhook request | ![External webhook receiver](docs/screenshots/07-webhook-receiver.png) |

## Webhook delivery lifecycle

1. An authenticated tenant submits an event. An optional `Idempotency-Key` prevents duplicate event creation for that tenant.
2. The API selects active endpoints whose event filters match. The event and its pending delivery rows are committed together.
3. The API attempts to publish delivery IDs to Celery. If publication fails, committed rows remain in PostgreSQL for the sweeper.
4. A worker claims a due delivery, persists an attempt and lease, then sends a signed request. Completion is accepted only while the worker holds the current lease token and replay generation.
5. A successful 2xx response marks the delivery `succeeded`. Retryable failures receive a persisted due time; terminal failures become `dead`.
6. Celery Beat schedules a sweep every 10 seconds. The sweeper claims due or expired-lease rows in bounded batches with PostgreSQL `SKIP LOCKED` and republishes them.

Delivery states are `pending`, `retrying`, `succeeded`, and `dead`. Network timeouts/connection errors and HTTP 408, 425, 429, and 5xx responses are retryable; the maximum is eight attempts per delivery generation. Backoff uses equal jitter, starts from a 30-second cap, and is capped at one hour. A valid HTTP 429 `Retry-After` value can extend the delay up to that cap.

Delivery is **at least once**, not exactly once. Receivers should deduplicate with `X-Webhook-Delivery-Id`. Requests include `X-Webhook-Signature: t=<unix>,v1=<hmac_sha256(secret, "<t>.<raw_body>")>`.

## Database overview

PostgreSQL is the authoritative store and Alembic manages schema changes.

| Table | Purpose |
|---|---|
| `users` | Tenant identities and Argon2 password hashes |
| `api_keys` | Tenant-owned key prefixes, hashes, revocation, and use metadata |
| `endpoints` | Destinations, event filters, and encrypted signing secrets |
| `events` | Accepted payloads and tenant-scoped idempotency fingerprints |
| `deliveries` | One event-to-endpoint work item, status, due time, lease, and replay generation |
| `delivery_attempts` | One record for each delivery attempt |
| `delivery_replays` | Audit metadata for user-requested delivery replays |
| `rate_limit_counters` | Fixed-window counters keyed by hashed identity |

IDs are UUIDs and timestamps are timezone-aware. Events and matching delivery rows are written in one transaction; `(event_id, endpoint_id)` is unique.

## API overview

Routes are versioned under `/v1`. Registration and login are public. `/v1/auth/me`, API key management, endpoint management, and event ingestion require a bearer JWT. Delivery list/detail/attempt and replay routes accept either a JWT or an API key in `X-API-Key`. `/v1/api-key/whoami` accepts an API key.

| Method and path | Authentication | Purpose |
|---|---|---|
| `GET /health` | None | Liveness |
| `GET /health/ready` | None | PostgreSQL and Redis readiness |
| `POST /v1/auth/register`, `POST /v1/auth/login` | None | Account registration and JWT issue |
| `GET /v1/auth/me` | JWT | Current user profile |
| `POST/GET /v1/api-keys`, `DELETE /v1/api-keys/{key_id}` | JWT | Create, list, and revoke API keys |
| `GET /v1/api-key/whoami` | API key | Verify API key identity |
| `POST/GET /v1/endpoints`, `GET/PATCH/DELETE /v1/endpoints/{endpoint_id}` | JWT | Manage webhook destinations |
| `POST /v1/events` | JWT | Accept event and create matching deliveries |
| `GET /v1/deliveries` | JWT or API key | Filtered, keyset-paginated delivery history |
| `GET /v1/deliveries/{delivery_id}` | JWT or API key | Safe delivery details |
| `GET /v1/deliveries/{delivery_id}/attempts` | JWT or API key | Attempt history |
| `POST /v1/deliveries/{delivery_id}/replay` | JWT or API key | Replay one eligible delivery |
| `POST /v1/deliveries/replay` | JWT or API key | Replay up to 100 specified deliveries |
| `POST /v1/events/{event_id}/replay` | JWT or API key | Replay existing deliveries for a tenant event |

### Representative requests

Create an endpoint. The `signing_secret` is returned only once in the response.

```http
POST /v1/endpoints
Authorization: Bearer <access_token>
Content-Type: application/json

{
  "url": "https://receiver.example.net/hooks/orders",
  "name": "Orders receiver",
  "event_types": ["order.created"]
}
```

Submit an event. Repeating a key with the same content returns the existing result; different content returns HTTP 409.

```http
POST /v1/events
Authorization: Bearer <access_token>
Idempotency-Key: order-demo-001
Content-Type: application/json

{
  "event_type": "order.created",
  "payload": {"order_id": "ord_123", "total": 25.5}
}
```

List failed deliveries and replay an eligible delivery:

```http
GET /v1/deliveries?status=dead&limit=25
Authorization: Bearer <access_token>

POST /v1/deliveries/<delivery_id>/replay
Authorization: Bearer <access_token>
Idempotency-Key: support-case-42
Content-Type: application/json

{"reason": "Receiver recovered after maintenance"}
```

The delivery list supports `status` (repeatable), `endpoint_id`, `event_id`, `event_type`, `created_from`, `created_to`, `limit` (1–100), and an opaque `cursor`. Replay is limited to existing `succeeded` or `dead` deliveries that satisfy cooldown and quota rules. Responses omit payloads, endpoint URLs, signing secrets, and lease tokens.

## Local development setup

### Prerequisites

- Python 3.12 (`>=3.12,<3.13` in `pyproject.toml`).
- Docker with Docker Compose v2 for PostgreSQL 16 and Redis 7.
- A terminal in the repository directory.

`.env.example` contains local-development defaults and example secret values. Copy it to `.env`, replace `SECRET_KEY` and `ENDPOINT_ENCRYPTION_KEY` with distinct generated values, and keep `.env` out of source control. Keep the encryption key recoverable and stable while stored endpoint secrets need to be decrypted.

Generate the key values with Python 3.12:

```shell
python3.12 -c "import secrets; print(secrets.token_urlsafe(48))"
python3.12 -c "import base64, secrets; print(base64.urlsafe_b64encode(secrets.token_bytes(32)).decode())"
```

Use the first for `SECRET_KEY` and the second for `ENDPOINT_ENCRYPTION_KEY`.

### Linux, macOS, or WSL

```shell
cp .env.example .env
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -e ".[dev]"
docker compose up -d postgres redis
```

Replace the two secret examples in `.env` before starting the API. Compose creates the development database `webhook`; create a separate test database once:

```shell
docker compose exec -T postgres psql -U webhook -d postgres -c "CREATE DATABASE webhook_test;"
```

For host-run commands, set loopback URLs in the current shell (overriding the Compose hostnames from `.env`), then migrate the development database:

```shell
export DATABASE_URL="postgresql+psycopg://webhook:webhook@localhost:5432/webhook"
export TEST_DATABASE_URL="postgresql+psycopg://webhook:webhook@localhost:5432/webhook_test"
export REDIS_URL="redis://localhost:6379/0"
python -m alembic upgrade head
```

Run the API with `python -m uvicorn app.main:app --reload --host 127.0.0.1 --port 8000 --no-proxy-headers`.

### Windows 11 with PowerShell

Install Python 3.12 and Docker Desktop. From the repository directory:

```powershell
Copy-Item .env.example .env
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -e ".[dev]"
docker compose up -d postgres redis
```

Generate keys in PowerShell with `py -3.12 -c` using these commands:

```powershell
py -3.12 -c "import secrets; print(secrets.token_urlsafe(48))"
py -3.12 -c "import base64, secrets; print(base64.urlsafe_b64encode(secrets.token_bytes(32)).decode())"
```

Replace the example secret values in `.env`, then create the test database once:

```powershell
docker compose exec -T postgres psql -U webhook -d postgres -c "CREATE DATABASE webhook_test;"
```

Set host-side database/Redis URLs in this PowerShell session and migrate:

```powershell
$env:DATABASE_URL = "postgresql+psycopg://webhook:webhook@localhost:5432/webhook"
$env:TEST_DATABASE_URL = "postgresql+psycopg://webhook:webhook@localhost:5432/webhook_test"
$env:REDIS_URL = "redis://localhost:6379/0"
python -m alembic upgrade head
```

Start the host API with `python -m uvicorn app.main:app --reload --host 127.0.0.1 --port 8000 --no-proxy-headers`. If activation is blocked, use `Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass` in that PowerShell window and activate again.

### Full Docker Compose application

Compose uses the internal PostgreSQL and Redis hostnames. After creating `.env`, replacing example keys, and creating `webhook_test`, start the stack:

```shell
docker compose up -d postgres redis
docker compose run --rm api alembic upgrade head
docker compose up --build -d api worker beat
docker compose ps
```

The API is bound to `127.0.0.1:8000`; open [Swagger UI](http://localhost:8000/docs). The mock receiver is optional and can be started with `docker compose --profile dev up -d mock-receiver`.

`docker compose stop` stops containers while retaining their volumes. `docker compose down` removes containers and the network but retains named volumes unless `--volumes` is supplied. Run exactly one Beat instance for the sweeper schedule.

## Migrations, tests, and lint

With PostgreSQL running and `DATABASE_URL` pointing to the development database:

```shell
python -m alembic upgrade head
python -m alembic current
python -m alembic check
```

The integration fixture requires `TEST_DATABASE_URL`, verifies it names a different database from `DATABASE_URL`, and applies migrations there. Use a disposable database such as `webhook_test`; never point it at the development database.

```shell
python -m pytest
python -m ruff check .
python -m ruff format --check .
git diff --check
```

The suite contains unit and PostgreSQL integration tests; the latest verified full test run passed 271 automated tests (182 pass locally without Docker, the 89 PostgreSQL integration tests skip and run in CI).

| Area | Test files | Tests |
|------|-----------|-------|
| Authentication and API keys | `test_auth_api`, `test_api_keys_api`, `test_api_key_security`, `test_auth_service`, `test_config` | 15 |
| Endpoints and events API | `test_endpoints_api`, `test_events_api`, `test_endpoint_schemas`, `test_endpoint_secrets` | 21 |
| Delivery pipeline, replays and recovery | `test_deliveries_api`, `test_delivery_attempts`, `test_delivery_replay_api`, `test_delivery_replay_schema`, `test_delivery_sweeper`, `test_delivery_logs`, `test_delivery_replays`, `test_delivery_service`, `test_phase6c_delivery_fencing` | 89 |
| Retry policy and worker tasks | `test_retry_policy`, `test_tasks` | 52 |
| SSRF defenses and security helpers | `test_ssrf`, `test_security` | 68 |
| Rate limiting and readiness | `test_rate_limiting`, `test_readiness_endpoint` | 10 |
| Health, schemas, mock receiver | `test_health`, `test_schemas`, `test_mock_receiver` | 16 |

Notable cases: SSRF tests cover redirect chains, DNS rebinding between preflight and connect, IPv4 and IPv6 private ranges, and fail-closed behaviour when the pinned transport is unavailable. Delivery tests cover lease fencing, sweeper recovery of unpublished work, and idempotent replay.

## GitHub Actions CI

`.github/workflows/ci.yml` runs on pushes to `main` and pull requests targeting `main`. It uses Python 3.12, provisions PostgreSQL 16 and Redis 7 with health checks, installs `.[dev]`, and runs Ruff lint, Ruff format verification, and the complete pytest suite against `webhook_test`. CI keys are generated for the job; `DATABASE_URL` points to a separate sentinel database.

## Security and limitations

- Passwords use Argon2. JWT signing uses `SECRET_KEY`; API keys are stored as hashes and their raw values are returned once.
- Endpoint signing secrets are encrypted with AES-256-GCM using `ENDPOINT_ENCRYPTION_KEY`. Losing the key prevents decrypting existing endpoint secrets.
- Delivery signs the exact JSON body bytes with HMAC-SHA256. Receivers should verify `X-Webhook-Signature` and deduplicate by `X-Webhook-Delivery-Id`.
- Webhook URLs must use HTTP or HTTPS and may not contain credentials or common local hostname patterns. Delivery checks all DNS answers are public, pins the connection to a validated numeric address, disables environment proxies, and validates redirect targets individually.
- Login limits use the direct TCP peer IP; event limits use tenant identity. The service does not currently trust proxy headers. Deployments behind a proxy need an explicit trusted-proxy policy.
- Redis is transport, not durable state. PostgreSQL rows are recovered by the sweeper, but delivery is at least once and receivers must deduplicate.
- SSRF pinning uses constrained httpx/httpcore transport hooks and fails closed if the expected transport is unavailable. Revalidate it when changing those dependency versions.

This repository contains no deployment workflow and makes no production-readiness claim. Circuit breaking, secret rotation, trusted-proxy configuration, and Phase 8 observability/polish remain deferred.

## Project structure

- `app/api/`: FastAPI routes and request dependencies.
- `app/core/`: Settings, security, time, logging, and redaction.
- `app/db/`: SQLAlchemy engine, sessions, and model registry.
- `app/models/`, `app/schemas/`: PostgreSQL entities and Pydantic API models.
- `app/services/`: Authentication, endpoint, event, delivery, replay, and safety logic.
- `app/worker/`: Celery application, worker tasks, and Beat schedule.
- `migrations/`: Alembic environment and versioned schema changes.
- `tests/integration/`, `tests/unit/`: PostgreSQL-backed API/delivery and focused tests.
- `tools/`: Development mock webhook receiver.
- `docs/`: Architecture and inspection documents.
- `.github/workflows/`: GitHub Actions CI.

## Deferred improvements

Explicitly deferred beyond completed Phases 1–7:

- A circuit breaker for destinations with repeated failures.
- Signing-secret rotation with a receiver overlap/coordination policy.
- Trusted-proxy configuration for deployments behind a reverse proxy.
- Phase 8 observability and polish.

## Demonstration

Captured verification output from a real local run (lint clean, 271 tests collected, 182 passed with the 89 PostgreSQL integration tests skipped for lack of a local database) is kept in [docs/demo-output.txt](docs/demo-output.txt). GitHub Actions provisions PostgreSQL 16 and Redis 7 and runs the full suite, so the CI badge at the top of this README is the end to end proof.

## License

MIT. See [LICENSE](LICENSE).
