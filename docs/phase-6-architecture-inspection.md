# Phase 6 Architecture Inspection

> **Superseded historical snapshot:** These findings describe the project at the time of inspection (2026-12-12) and do not represent the current implementation status.

Inspection date: 2026-12-12

Repository: `webhook-platform`
Scope: source inspection only. No application, test, migration, README, or milestone files were changed. No tests were run for this inspection.

## Executive summary

Phase 5 delivery reliability is implemented in the current code: PostgreSQL stores delivery state, retry due times and lease tokens; Celery transports task identifiers; the delivery service records per-request attempts; and Beat periodically invokes a PostgreSQL sweeper. Phase 6 is pending. The inspected code exposes no delivery listing/detail API, attempt listing API, replay operation, replay status/metadata, or replay-related tests. Existing delivery records can only be inspected internally (database/tests/logs); endpoint and event APIs are tenant-scoped.

The report uses relative paths from repository root. Excerpts are intentionally short and omit credentials, signing secrets, tokens, and personal/production data. Test examples use synthetic `.example.test` destinations; sensitive fixture payload values are described but not reproduced.

## Project structure

Source tree (Python source files; caches and generated artifacts omitted):

```text
app/
  __init__.py
  main.py
  api/
    __init__.py
    deps.py
    router.py
    routes/
      __init__.py
      api_key_diagnostic.py
      api_keys.py
      auth.py
      endpoints.py
      events.py
      health.py
  core/
    __init__.py
    config.py
    endpoint_secrets.py
    logging.py
    security.py
    time.py
  db/
    __init__.py
    base.py
    session.py
  models/
    __init__.py
    api_key.py
    delivery.py
    delivery_attempt.py
    endpoint.py
    event.py
    user.py
  schemas/
    __init__.py
    api_key.py
    auth.py
    endpoint.py
  services/
    __init__.py
    api_keys.py
    auth.py
    delivery.py
    dispatch.py
    endpoints.py
    events.py
    ownership.py
    retry_policy.py
    sweeper.py
  worker/
    __init__.py
    celery_app.py
    tasks.py
tests/
  __init__.py
  conftest.py
  integration/
    __init__.py
    helpers.py
    test_api_keys_api.py
    test_auth_api.py
    test_delivery_attempts.py
    test_delivery_sweeper.py
    test_endpoints_api.py
    test_events_api.py
    test_readiness_endpoint.py
  unit/
    __init__.py
    test_api_key_security.py
    test_auth_service.py
    test_config.py
    test_delivery_service.py
    test_endpoint_schemas.py
    test_endpoint_secrets.py
    test_health.py
    test_mock_receiver.py
    test_retry_policy.py
    test_schemas.py
    test_security.py
    test_tasks.py
```

There are no replay-named test files in `tests/`; `test_delivery_attempts.py` and `test_delivery_sweeper.py` cover delivery execution/reliability, not an API replay feature.

## Models, schema, constraints, and relations

### User/tenant

`app/models/user.py` defines `User` in `users`: UUID primary key, unique non-null email, password hash, active flag and timezone-aware created/updated timestamps. The tenant identity passed through routes/services is `User.id` / `user_id`.

### Endpoint

`app/models/endpoint.py` defines `Endpoint` in `endpoints`: UUID PK; `user_id` FK to `users.id` with cascade delete; URL, optional name/description, nullable JSON event type filter, active flag, encrypted signing-secret bytes, timestamps. Index: `(user_id, is_active)`. Secret material is stored encrypted; endpoint creation returns the generated secret once (see `app/services/endpoints.py` and `app/api/routes/endpoints.py`).

### Event

`app/models/event.py` defines `Event` in `events`: UUID PK; tenant FK; event type; JSON payload; optional idempotency key; SHA-256 payload fingerprint; `status` defaulting to `accepted`; created timestamp. Unique constraint `(user_id, idempotency_key)` and index `(user_id, created_at)`. PostgreSQL migration names the unique constraint `uq_events_user_id` (model declares the two columns without an explicit name).

### Delivery

`app/models/delivery.py` defines `Delivery` in `deliveries`: UUID PK; FKs to event, endpoint and user (each cascade delete); status; `next_attempt_at`; lease expiration/token; timestamps. Unique `(event_id, endpoint_id)`. Checks:

```python
status IN ('pending', 'retrying', 'succeeded', 'dead')
(lease_token IS NULL) = (lease_expires_at IS NULL)
```

Indexes: `(user_id, status)` and `(status, next_attempt_at)`. SQLAlchemy relationship `attempts` is ordered by attempt number and configured with `all, delete-orphan`.

### DeliveryAttempt

`app/models/delivery_attempt.py` defines `DeliveryAttempt` in `delivery_attempts`: UUID PK; delivery FK with cascade delete; positive attempt number; start/completion timestamps; optional HTTP status, duration, error category/message; outcome default `in_progress`; created timestamp. Unique `(delivery_id, attempt_number)`, check `attempt_number > 0`, and relationship back to `Delivery`.

### Migration history: latest three

Exact files, ordered:

1. `migrations/versions/20261212_02_events_endpoints_deliveries.py` (`20261212_02`, parent `20261212_01`): creates endpoint, event and delivery tables; tenant/resource FKs; event idempotency unique constraint; endpoint/user and event/user indexes; delivery `(event_id, endpoint_id)` uniqueness and `(user_id, status)` index.
2. `migrations/versions/20261212_03_delivery_attempts.py` (`20261212_03`, parent `20261212_02`): adds `delivery_attempts`, FK cascade, positive attempt check and per-delivery attempt-number uniqueness.
3. `migrations/versions/20261212_04_delivery_retry_state.py` (`20261212_04`, parent `20261212_03`): adds `next_attempt_at`, `lease_expires_at`, `lease_token`; backfills pending/retrying as eligible and succeeded as unscheduled; adds the four-state status check, paired lease-nullness check and `(status, next_attempt_at)` index.

The `User` table is established by an earlier migration, outside the requested latest three. Models and migrations agree on the substantive relationships above. Timestamps are timezone-aware and UUID identifiers are used.

## Delivery processing, transitions, leases, and fencing

### Processing implementation

`app/services/delivery.py::process_delivery(delivery_id, lease_token=None)` loads the delivery, endpoint and event joined by IDs and verifies the same `user_id` across them while locking the delivery row. It uses PostgreSQL `now()` for due/lease checks. With a supplied token it rejects a mismatched, missing, or expired lease as `stale`. Without a supplied token, it refuses a future due time or a currently leased row. It calculates the next attempt number as `max(attempt_number)+1`; if already greater than eight it marks the delivery `dead` without an extra HTTP request.

Before HTTP, it decrypts the endpoint secret and serializes the persisted JSON payload as compact UTF-8 JSON (without NaN). It creates an `in_progress` `DeliveryAttempt`, rotates the dispatch lease to a fresh execution token, gives it a 60-second expiry, sets delivery status to `retrying`, and sets `next_attempt_at` to the lease expiry. The attempt and lease update commit together before the outbound request. If the lease is no longer active immediately afterward, it closes the attempt as `stale_worker` and does not send.

The request is a POST with a 10-second read timeout (and explicit connect/write/pool timeouts), content type JSON, `X-Webhook-Signature: t=<unix>,v1=<HMAC-SHA256(secret, t + '.' + raw_body)>`, plus stable `X-Webhook-Delivery-Id`. Response bodies are not persisted by this path. A 2xx response succeeds; other HTTP responses and caught `httpx.HTTPError`s are classified and finalized as an attempt.

### Actual status transitions

```text
new fan-out row: pending
sweeper claim: pending/retrying -> retrying (lease assigned; no attempt yet)
worker execution claim: pending/retrying -> retrying (execution lease + attempt row)
2xx response: retrying -> succeeded; next_attempt_at cleared
retryable network/HTTP failure below limit: retrying -> retrying; due time persisted
permanent HTTP failure or 8th retryable failure: retrying -> dead; due time cleared
stale/expired/replaced worker completion: attempt outcome -> stale_worker; delivery state is not overwritten
```

A claim by the sweeper changes the status to `retrying` before an HTTP attempt exists. `dead` is a delivery status, not a separate DLQ table. Source status literals and checks are in `app/models/delivery.py`, `app/services/delivery.py`, `app/services/sweeper.py`, and the retry-state migration.

### Token fencing

`app/services/sweeper.py::claim_due_deliveries` selects only pending/retrying rows due by PostgreSQL time and without a live lease. It orders deterministically, limits a batch to 100, and uses `FOR UPDATE SKIP LOCKED`. Each claim gets a UUID token and a 60-second lease; the claim transaction commits before publishing.

`app/services/dispatch.py::enqueue_delivery` sends only string delivery ID and optional lease token to Celery on `webhooks`. On worker start, `process_delivery` validates this dispatch token and rotates it to a new execution token, so duplicate task copies with the old token are rejected after the first worker claims. `_finalize_attempt` updates the delivery only with a conditional update matching delivery ID, current execution token and unexpired lease (`lease_expires_at > func.now()`). If that conditional update affects no row, attempt history is retained and marked `stale_worker`; the newer delivery state remains authoritative. The DB constraint requires lease token and expiry to be both null or both present.

## Retry policy, sweeper, dispatch, and scheduling

`app/services/retry_policy.py` is a pure policy module:

- `MAX_ATTEMPTS = 8`; first backoff cap 30 seconds, doubling per attempt and capped at one hour.
- Equal jitter returns from half the cap through the full cap.
- Retryable HTTP statuses: 408, 425, 429, and 5xx. Redirects and other responses are permanent.
- Retryable transport categories: timeout and connection error. Other categories are terminal.
- `Retry-After` accepts delta seconds or an HTTP date; it is applied only to 429 and capped at one hour; malformed/negative/non-finite values are ignored.
- Permanent failures and the eighth failure do not retry.

`app/services/sweeper.py::sweep_due_deliveries` publishes each committed claim independently. Publication errors increment `failed`, log delivery ID and error type only, and leave the DB lease to expire for later recovery. It does not use Celery autoretry. Return shape is counts: `claimed`, `dispatched`, `failed`.

`app/worker/celery_app.py` uses Redis as broker, sets `backend=None`, JSON serialization, UTC enablement, default/route queue `webhooks`, and Beat schedule `deliveries.sweep` every 10 seconds on that queue. `app/worker/tasks.py` exposes `deliveries.deliver` and `deliveries.sweep`; the sweep task logs counts. README documents a separate Beat process, persistent Compose schedule state, and one Beat instance.

## Authentication and tenant isolation

`app/api/deps.py` supports bearer authentication via `HTTPBearer` and `X-API-Key` via `APIKeyHeader`. `get_current_user` decodes the bearer JWT, parses `sub` as a UUID, then loads an active user; missing/invalid/inactive credentials return 401. `app/services/auth.py` normalizes email, uses the password security helpers (Argon2), provides generic invalid-credential errors, and upgrades hashes when needed. `auth.py` exposes register/login/me; registration maps duplicate email to 409 and response models exclude password hash. Tokens are short lived per settings.

`get_api_key_identity` authenticates the key and returns its owning user and key record. The inspected event and endpoint routers use `get_current_user` (bearer); API key functionality exists through dedicated routes. `app/services/ownership.py::user_owned` adds `model.user_id == user_id` to SQL statements. Endpoint CRUD services and event ingestion apply tenant filters; event fan-out selects only the current user's active endpoints. Deliveries persist their own `user_id`; delivery processing also cross-checks delivery, endpoint and event tenant IDs. Existing milestone/test evidence states cross-tenant delivery GET/PATCH/DELETE receive 404, but no delivery router is currently present, so there is no exposed delivery resource endpoint to authorize.

## API conventions and existing routes

`app/api/router.py` mounts versioned routes; inspected routers define:

- Auth (`app/api/routes/auth.py`): `POST /v1/auth/register` (201), `POST /v1/auth/login` (200 token), `GET /v1/auth/me` (200).
- Endpoints (`app/api/routes/endpoints.py`): `POST /v1/endpoints` (201; raw signing secret returned once), `GET /v1/endpoints` (list), `GET /v1/endpoints/{endpoint_id}` (get), `PATCH /v1/endpoints/{endpoint_id}` (partial update, no secret field), `DELETE /v1/endpoints/{endpoint_id}` (204 soft deactivate). Missing or cross-tenant endpoint IDs map to 404.
- Events (`app/api/routes/events.py`): `POST /v1/events` (202 newly accepted; `Idempotency-Key` optional, 1-255 chars). Same tenant/key and same payload returns existing event with 200; different content returns 409. Event and matching active endpoint delivery fan-out is transactional in `app/services/events.py`.

Routes use Pydantic request/response schemas, FastAPI dependencies and service calls; business operations reside in services. There are no delivery/attempt list, detail, or replay routes in the current tree. The integration test explicitly asserts that delivery-list/replay routes are absent by checking unknown delivery URL requests return 404.

## Tests and database setup

### Fixture setup

`tests/conftest.py` sets a generated test encryption key only if the variable is absent; the value is not printed or included here. Unit HTTP client fixture uses `TestClient`. The session-scoped `test_engine` requires `TEST_DATABASE_URL`, skips PostgreSQL integration tests when unset, rejects a URL matching `DATABASE_URL`, and runs Alembic upgrade to head. Per-test DB fixtures wrap a connection transaction and roll it back; sessions use savepoints so application commits remain inside the outer rollback. `db_client` overrides `get_db` to that transaction and replaces event enqueue with a no-op.

### Representative delivery integration test

`tests/integration/test_delivery_attempts.py::test_http_responses_persist_attempt_and_retry_state` parameterizes success, permanent and retryable responses, invokes the real delivery service with PostgreSQL-backed sessions and `respx` HTTP mocking, then checks delivery status, lease clearing, one numbered attempt, timestamps, result fields and due time. It asserts logs omit the fixture signing secret, payload marker and receiver URL. The receiver URL fixture itself is synthetic; the signing secret and sensitive payload values are deliberately omitted from this report.

Other tests in that file cover retry numbering, attempt limit, network errors and stale-token completion. Sweeper concurrency/recovery tests are in `tests/integration/test_delivery_sweeper.py`.

### Representative API integration test

`tests/integration/test_events_api.py::test_event_ingestion_fans_out_to_matching_active_endpoints` creates a user and endpoints through the API, ingests an event, then verifies only active matching endpoints receive pending deliveries. The same module tests tenant-scoped idempotency, mismatch 409, transactional rollback and cross-tenant fan-out isolation. `tests/integration/test_auth_api.py` verifies registration normalization, generic credential failures, inactive users, token claims/expiry and password rehashing. No replay-related tests or replay implementation were found.

## Documentation findings

`README.md` documents authentication, endpoint/event APIs, payload bounds, delivery signing, attempt persistence, retry policy, terminal `dead` status, PostgreSQL sweeper/leases, Beat cadence, at-least-once semantics and receiver deduplication using the stable delivery ID. It documents database/test setup and does not document a delivery logs or replay API.

`milestone.md` marks P1-P5 done and P6 “Logs and replay” pending. P6 checklist items are delivery/attempt listing and filters, replay one, replay dead letters, replay event, and tests. It records P5 backoff, attempt cap, dead state, SKIP LOCKED leasing, token fencing, Beat schedule and reliability verification. Those statements align with the inspected source; P6 functions remain absent.

## Existing functionality versus Phase 6 gaps

| Capability | Current code | Phase 6 gap implied by milestone |
|---|---|---|
| Persist delivery and per-request attempt history | Present (`Delivery`, `DeliveryAttempt`) | No tenant-facing listing/detail representation or attempt history endpoint |
| Retry and dead-letter status | Present (`retrying`, `dead`) | No documented or exposed replay operation |
| List/filter deliveries and attempts | No delivery/attempt API router or service listing functions found | Design routes, filters, pagination/order and response schemas |
| Replay one delivery | No replay service/task/API found | Define eligibility, reset/clone semantics, audit/history and dispatch behavior |
| Replay dead letters | No bulk dead-letter replay behavior found | Define tenant-scoped selection, limits and partial failure semantics |
| Replay an event | No event replay behavior found | Define whether to re-fan-out to current endpoints or replay existing deliveries; current fan-out is creation-time only |
| Replay tests | No replay-specific tests found | Add integration coverage for authorization, transitions, idempotency/concurrency and dispatch |

No replay semantics should be inferred from the current retry implementation: automatic retry reuses an existing delivery and increments its attempt number; it is not a user-requested replay feature. Current event fan-out creates one delivery per currently active matching endpoint at ingest time, with `(event_id, endpoint_id)` uniqueness. Any Phase 6 plan should make replay semantics explicit against these existing data/constraint choices.

## Key source excerpts

Representative literal excerpts from the inspected source:

`app/models/delivery.py`:

```python
CheckConstraint("status IN ('pending', 'retrying', 'succeeded', 'dead')", name="valid_status")
CheckConstraint("(lease_token IS NULL) = (lease_expires_at IS NULL)", name="complete_lease")
UniqueConstraint("event_id", "endpoint_id")
```

`app/services/retry_policy.py`:

```python
MAX_ATTEMPTS = 8
INITIAL_BACKOFF_SECONDS = 30.0
MAX_BACKOFF_SECONDS = 3600.0
```

`app/worker/celery_app.py`:

```python
"sweep-due-deliveries": {
    "task": "deliveries.sweep",
    "schedule": 10.0,
    "options": {"queue": "webhooks"},
}
```

`app/services/delivery.py` completion fence:

```python
.where(
    Delivery.id == delivery_id,
    Delivery.lease_token == claim_token,
    Delivery.lease_expires_at > func.now(),
)
```

`app/services/ownership.py`:

```python
return statement.where(model.user_id == user_id)
```
