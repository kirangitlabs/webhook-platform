# Webhook Platform

A multi-tenant webhook delivery API built with FastAPI and PostgreSQL. It accepts events, matches them to endpoint subscriptions, and delivers signed HTTP requests with durable retries, delivery logs, and replay controls. The project is intended as a readable portfolio example of authentication, tenant isolation, database-backed job state, and reliable background processing.

## Features

- JWT authentication, Argon2 password hashing, and revocable API keys whose raw values are shown only once.
- Tenant-scoped endpoint management, event ingestion, and persistent idempotency keys.
- HMAC-signed webhook requests and encrypted endpoint signing secrets.
- Celery workers with application-managed retry policy, PostgreSQL leases, fencing, and a periodic database sweeper.
- Tenant-scoped delivery and attempt history, safe error redaction, keyset pagination, and single, bulk, and event-level replay.
- PostgreSQL-backed fixed-window rate limits for login attempts and new event ingestion.
- Liveness and dependency readiness endpoints.

## Technology

Python 3.12, FastAPI, Pydantic v2 and pydantic-settings, SQLAlchemy 2, psycopg 3, Alembic, PostgreSQL 16, Redis 7, Celery, httpx/httpcore, PyJWT, argon2-cffi, pytest, respx, and Ruff. PostgreSQL is the source of truth for delivery state; Redis carries Celery messages.

## Architecture and layout

HTTP routes validate requests and call services; services implement business rules and use SQLAlchemy models. Pydantic schemas define request and response shapes. Celery worker tasks call the delivery service, while the PostgreSQL sweeper recovers due work and expired leases. Alembic owns schema changes.

```text
app/
  api/routes/       FastAPI route handlers
  core/             Settings, security, time, logging, and redaction
  db/               SQLAlchemy session and model registry
  models/           PostgreSQL entities
  schemas/          Validated API request and response models
  services/         Authentication, endpoint, event, delivery, and replay logic
  worker/           Celery application and tasks
migrations/         Alembic configuration and revisions
tests/              Unit and PostgreSQL integration tests
tools/              Development mock webhook receiver
docker-compose.yml  API/worker/Beat plus PostgreSQL and Redis services
```

## Windows 11 local setup

Install Python 3.12 and Docker Desktop, start Docker Desktop, and use PowerShell from the repository directory. Docker Compose uses the `postgres` service (PostgreSQL 16) and `redis` service (Redis 7). Their ports are published on loopback so Python processes on Windows can connect. The `api`, `worker`, and `beat` services are available when running the full Compose stack.

On a fresh clone, copy the included local-development defaults to create `.env`, then replace the example secret values with development secrets. `.env.example` contains usable local-development defaults as well as example secret values; it is not exclusively placeholders. Do not commit `.env`.

```powershell
Copy-Item .env.example .env
```

Generate independent secret values with:

```powershell
py -3.12 -c "import secrets; print(secrets.token_urlsafe(64))"
py -3.12 -c "import base64,secrets; print(base64.urlsafe_b64encode(secrets.token_bytes(32)).decode())"
```

Use the first value for `SECRET_KEY` and the second for `ENDPOINT_ENCRYPTION_KEY`. The encryption key must remain stable: losing it prevents decrypting stored endpoint signing secrets. `.env.example` lists supported environment variables and local-development defaults. Its database and Redis URLs use Compose hostnames; the following local-Python commands override those with loopback addresses for the current PowerShell session.

### Create and activate the virtual environment

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -e ".[dev]"
```

If PowerShell blocks activation, use `Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass` in that PowerShell window, then activate again.

### Start PostgreSQL and Redis

```powershell
docker compose up -d postgres redis
docker compose ps
```

Wait until both services report healthy. Keep Docker Desktop running while using the local API. The default Compose database is `webhook` with user/password `webhook`, suitable only for local development.

### Configure host connections and migrate

Set connection URLs for local Python tools. These overrides do not edit `.env` and apply only to the current PowerShell window:

```powershell
$env:DATABASE_URL = "postgresql+psycopg://webhook:webhook@localhost:5432/webhook"
$env:REDIS_URL = "redis://localhost:6379/0"
$env:TEST_DATABASE_URL = "postgresql+psycopg://webhook:webhook@localhost:5432/webhook_test"
docker compose stop api worker beat
python -m alembic upgrade head
```

Stop old API/worker/Beat processes before applying schema changes. The migration command creates/updates the configured development database. Run it again after pulling schema changes. Keep `TEST_DATABASE_URL` pointed at a separate disposable test database; the integration suite applies migrations there and must never target the development database.

### Start FastAPI and open the docs

In the same activated PowerShell window with the local connection variables set:

```powershell
python -m uvicorn app.main:app --reload --host 127.0.0.1 --port 8000 --no-proxy-headers
```

Open Swagger UI at [http://localhost:8000/docs](http://localhost:8000/docs). OpenAPI JSON is at `http://localhost:8000/openapi.json`; liveness and readiness are `/health` and `/health/ready`. Swagger operations include request and response models generated from the Pydantic schemas.

The local API command starts only FastAPI. To process queued webhook requests and scheduled retries, open a second PowerShell window without the host `DATABASE_URL` and `REDIS_URL` overrides, then start the Compose `worker` and single-instance `beat` services. Compose uses its `postgres` and `redis` service hostnames inside containers:

```powershell
docker compose up -d --build worker beat
```

Or run the entire containerized application with `docker compose up --build -d` after configuring `.env` for Compose hostnames. Run exactly one Beat instance.

### Stop services

Stop containers without deleting database data or named volumes:

```powershell
# In the uvicorn window, press Ctrl+C.
# In the PowerShell window used for Compose:
docker compose stop api worker beat postgres redis
```

`docker compose stop postgres redis` stops only infrastructure. `docker compose down` removes the containers and network but retains named data volumes unless `--volumes` is explicitly supplied. Do not use volume removal if you need the local database contents.

## Tests, lint, and migrations

With PostgreSQL running, the test URL set to a dedicated test database, and the virtual environment active:

```powershell
python -m pytest
python -m ruff check .
python -m ruff format --check .
python -m alembic check
git diff --check
```

The integration fixture upgrades the dedicated `TEST_DATABASE_URL`. Alembic `check` compares the current database schema with model metadata. It requires the database URL and database to be reachable.

## Request rate limits

The API uses PostgreSQL-backed atomic fixed-window counters shared by all API processes. Login is limited by the direct TCP client IP and counts every attempt, including invalid credentials. New event ingestion is limited by authenticated user ID. A matching event idempotency replay is resolved before consuming a new-event allowance. Both bundled Uvicorn commands disable proxy-header handling, so the limiter sees the direct socket peer and ignores client-supplied forwarding headers. Deploy behind a proxy only after adding an explicit trusted-proxy policy.

Defaults are 10 login attempts and 120 new event submissions per 60-second fixed window. Configure them with `LOGIN_RATE_LIMIT_REQUESTS`, `EVENT_RATE_LIMIT_REQUESTS`, and `RATE_LIMIT_WINDOW_SECONDS`. A limited request receives HTTP 429 and a `Retry-After` header containing the remaining whole seconds in the current window. If PostgreSQL cannot safely update a counter, the request fails closed with HTTP 503 and `Retry-After: 1`; rate limiting is never silently bypassed. Counter keys are stored as SHA-256 hashes, and expired window rows are opportunistically removed as later requests arrive.

The current Phase 7 scope defers the circuit breaker and secret rotation. Delivery already has persistent retry, lease, and recovery behavior, while secret replacement needs a receiver coordination/overlap policy; both add operational state beyond the approved hardening goal for this portfolio iteration.

## API overview and example requests

All `/v1` endpoints require authentication unless stated otherwise. Use a JWT in `Authorization: Bearer <ACCESS_TOKEN>` or an API key in `X-API-Key`; delivery log and replay routes support either method. Authentication, key management, endpoints, event ingestion, delivery logs, and replay operations are grouped in Swagger by tag.

| Method and path | Purpose |
|---|---|
| `GET /health`, `GET /health/ready` | Liveness and PostgreSQL/Redis readiness |
| `POST /v1/auth/register`, `POST /v1/auth/login`, `GET /v1/auth/me` | Account and JWT lifecycle |
| `POST /v1/api-keys`, `GET /v1/api-keys`, `DELETE /v1/api-keys/{key_id}` | Create, list, and revoke API keys |
| `POST /v1/endpoints`, `GET /v1/endpoints`, `GET/PATCH/DELETE /v1/endpoints/{endpoint_id}` | Manage tenant webhook destinations |
| `POST /v1/events` | Persist an event and fan it out to matching active endpoints |
| `GET /v1/deliveries`, `GET /v1/deliveries/{id}`, `GET /v1/deliveries/{id}/attempts` | Browse tenant delivery and attempt history |
| `POST /v1/deliveries/{id}/replay`, `POST /v1/deliveries/replay`, `POST /v1/events/{id}/replay` | Request single, bulk, or event-level replay |

Register, then log in and copy the returned access token:

```powershell
$body = @{ email = "developer@example.com"; password = "a-long-local-password" } | ConvertTo-Json
Invoke-RestMethod -Method Post -Uri http://localhost:8000/v1/auth/register -ContentType "application/json" -Body $body
$login = Invoke-RestMethod -Method Post -Uri http://localhost:8000/v1/auth/login -ContentType "application/json" -Body $body
$token = $login.access_token
$headers = @{ Authorization = "Bearer $token" }
```

Create an endpoint subscribed to `order.created`, then send an event with an optional idempotency key:

```powershell
$endpoint = @{ url = "https://webhook.site/your-test-url"; name = "Local demo"; event_types = @("order.created") } | ConvertTo-Json
Invoke-RestMethod -Method Post -Uri http://localhost:8000/v1/endpoints -Headers $headers -ContentType "application/json" -Body $endpoint
$event = @{ event_type = "order.created"; payload = @{ order_id = "ord_123"; total = 25.5 } } | ConvertTo-Json -Depth 5
Invoke-RestMethod -Method Post -Uri http://localhost:8000/v1/events -Headers ($headers + @{ "Idempotency-Key" = "order-demo-001" }) -ContentType "application/json" -Body $event
```

Endpoint creation returns `signing_secret` once. Store it securely. Webhook URLs are checked again at delivery: every DNS answer must be public, and new sockets connect to a validated numeric address while retaining the hostname for TLS verification and the HTTP Host header. Redirects are followed manually and each target is checked; environment proxies are disabled for delivery. Delivery is at least once, so receivers should deduplicate using the stable `X-Webhook-Delivery-Id` header.

Delivery logs accept filters including repeatable `status`, `endpoint_id`, `event_id`, `event_type`, `created_from`, `created_to`, `limit` (maximum 100), and an opaque `cursor`. Replay accepts an optional reason and `Idempotency-Key`; ineligible deliveries return item-level rejections for bulk/event requests. Responses intentionally omit payloads, endpoint URLs, credentials, and lease tokens.

## GitHub and secret handling

`.gitignore` excludes `.env` (while allowing `.env.example`), virtual environments, Python/test/lint caches, coverage output, build artifacts, and IDE settings. Keep real database passwords, JWT keys, endpoint encryption keys, API keys, and webhook signing secrets out of source control and logs. Review `git status` before publishing and commit only files you intend to share.
