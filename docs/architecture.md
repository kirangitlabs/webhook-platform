# Webhook Platform Architecture

This document describes the implemented architecture in this repository. The project is a portfolio and development implementation; it does not claim production readiness. See the [README](../README.md) for setup and API examples.

## System components

```mermaid
flowchart TB
    producer[Producer or API client]

    subgraph api_app[FastAPI application]
        routes[API routers]
        deps[Authentication and database dependencies]
        services[Application services]
        routes --> deps
        routes --> services
        deps --> services
    end

    database[(PostgreSQL)]
    broker[(Redis Celery broker)]
    beat[Celery Beat]
    worker[Celery worker]
    destination[Webhook receiver]

    producer -->|HTTP JSON| routes
    services -->|Read and write durable state| database
    services -.->|Publish delivery IDs| broker
    beat -->|Schedule sweep task every 10 seconds| broker
    broker -->|Deliver tasks| worker
    worker -->|Claim rows and persist attempts/outcomes| database
    worker -->|Signed HTTP request| destination
```

The API and worker share the same application services and PostgreSQL models. Redis carries Celery messages only. Celery result storage is disabled; PostgreSQL remains authoritative for event, delivery, attempt, and replay state.

## Component responsibilities

| Component | Responsibility |
|---|---|
| FastAPI routers | Parse and validate HTTP input, enforce route dependencies, call a service, and shape responses. Business rules stay in services. |
| Authentication dependencies | JWT-only routes require a bearer token. Routes that allow either form resolve an active tenant from a JWT or API key and reject requests that send both credentials. |
| Services | Implement registration, key management, endpoint management, event idempotency/fan-out, rate limits, delivery queries, retry decisions, replay, and outbound safety. |
| SQLAlchemy models and PostgreSQL | Persist users, keys, endpoints, events, delivery state, one row per delivery attempt, replay audit rows, and rate-limit counters. PostgreSQL constraints protect ownership and uniqueness. |
| Redis | Broker for Celery delivery and sweep task messages. It does not hold the canonical delivery state. |
| Celery worker | Process delivery IDs, write attempts and state transitions, send HTTP requests, and run the PostgreSQL sweeper task. |
| Celery Beat | Publish a sweep task every 10 seconds to the `webhooks` queue. Run one Beat instance for the schedule. |
| Alembic | Apply versioned schema changes to the configured PostgreSQL database. |

## Event ingestion and delivery flow

```mermaid
sequenceDiagram
    participant Client
    participant API as FastAPI
    participant DB as PostgreSQL
    participant Redis as Redis broker
    participant Worker as Celery worker
    participant Receiver as Webhook receiver

    Client->>API: Submit a new event with JWT and optional Idempotency-Key
    API->>DB: Find existing tenant key and enforce rate limit
    API->>DB: Insert Event and matching pending Deliveries in one transaction
    DB-->>API: Commit
    API-->>Redis: Best-effort publish delivery IDs
    API-->>Client: 202 accepted with event ID and pending count
    Redis-->>Worker: Deliver task
    Worker->>DB: Lock delivery and persist lease plus in-progress attempt
    Worker->>Receiver: Signed HTTP request
    Receiver-->>Worker: HTTP response or connection error
    Worker->>DB: Fence completion and persist attempt outcome and next state
```

The event payload is a JSON object bounded by `EVENT_PAYLOAD_MAX_BYTES` (default 262,144 bytes). Active endpoints for the tenant match when their event filter is `null` or contains the event type. The event and all matching delivery rows commit together. Event idempotency is scoped to the user; the service hashes canonical event type and payload data. Reusing a key with the same content returns the existing event; different content returns HTTP 409. An idempotent repeat is resolved before consuming a new-event rate-limit allowance.

After the database commit, the API best-effort publishes the new delivery IDs. A queue failure does not roll back the durable rows. The scheduled sweeper later finds pending or retrying rows that are due, claims them in bounded batches, and publishes them for processing.

## Retry, lease, and recovery flow

The persisted delivery status is one of `pending`, `retrying`, `succeeded`, or `dead`. Each delivery attempt has one `delivery_attempts` row. Attempt numbers continue across replays; the delivery stores an `attempt_base` and replay generation so the eight-attempt limit applies to each generation.

| Result | Behavior |
|---|---|
| HTTP 2xx | Mark `succeeded`, clear the lease, and leave no next attempt due. |
| Timeout, connection error, HTTP 408, 425, 429, or 5xx | Retry while the current generation has attempts remaining. Persist the next due time. |
| Other HTTP response or exhausted retry allowance | Mark `dead` and clear the next attempt time. |

The retry policy is application code, not Celery autoretry. Equal-jitter backoff starts with a 30-second interval cap and grows exponentially to a one-hour cap. A valid `Retry-After` on HTTP 429 may increase the delay, also capped at one hour. The request timeout budget is bounded below the 60-second delivery lease.

The sweeper uses PostgreSQL time and `SELECT ... FOR UPDATE SKIP LOCKED` to claim due rows or rows whose lease expired. It writes a lease token and expiry, commits, then publishes tasks. If publication fails, the lease is left to expire so a later sweep can recover it. A worker validates a dispatched token, takes a new execution lease, and records the attempt before the network call. Completion updates require the current unexpired token and replay generation; a stale worker cannot overwrite a newer result.

```mermaid
flowchart LR
    beat[Beat every 10 seconds] --> broker[(Redis)]
    broker --> sweep[Worker runs sweep task]
    sweep -->|Lock due rows with SKIP LOCKED and set lease token| db[(PostgreSQL)]
    sweep -->|Publish delivery ID and token| broker
    broker --> delivery[Worker processes delivery]
    delivery -->|Verify token, persist attempt, send request| receiver[Receiver]
    delivery -->|Fence and persist outcome / next due time| db
```

## Replay flow

Replay changes the state of an existing delivery; it does not re-fan-out an event to endpoints that were added later. Event-level replay selects only delivery rows originally created for that tenant event.

1. A tenant asks to replay one delivery, a list of up to 100 delivery IDs, or existing deliveries for one event. A non-empty reason is required.
2. The service locks the tenant row and relevant delivery rows, checks tenant ownership, eligibility, cooldown, per-delivery limit, and tenant quota.
3. Eligible records receive a `delivery_replays` audit row and return to `pending`; replay count and attempt base are updated in the same transaction.
4. After commit, the service best-effort publishes the eligible delivery IDs. The sweeper recovers rows if publication fails.

Defaults are a 60-second per-delivery cooldown, at most 5 replays per delivery, and a tenant limit of 20 replay requests per 3,600-second window. These values are configured by `DELIVERY_REPLAY_COOLDOWN_SECONDS`, `DELIVERY_REPLAY_MAX_PER_DELIVERY`, `DELIVERY_REPLAY_TENANT_QUOTA`, and `DELIVERY_REPLAY_QUOTA_WINDOW_SECONDS`. Only `succeeded` and `dead` deliveries without an active lease are eligible. Optional `Idempotency-Key` values are stored per delivery; replay acceptance is persisted before dispatch.

Bulk and event replay return an itemized response: eligible rows may be accepted while other rows are rejected with a reason. Single-delivery replay returns a conflict for an ineligible delivery and a rate-limit response when the tenant quota is reached.

## Authentication and tenant isolation

- Registration and login are public. Login normalizes email, verifies an Argon2 hash, and returns a short-lived HS256 JWT with the user UUID as its subject.
- `/v1/auth/me`, API-key management, endpoint management, and event ingestion require a bearer JWT.
- Delivery log and replay routes accept either a bearer JWT or an API key in `X-API-Key`. The identity diagnostic route `/v1/api-key/whoami` is API-key-only. Sending both credential forms is rejected.
- API keys are high-entropy values; only the prefix and SHA-256 digest are stored. The raw key is returned once. Revocation sets a timestamp.
- Queries for tenant-owned resources include `user_id`; deliveries additionally retain the tenant identity needed for scoped audit relationships. Cross-tenant resource lookups are treated as not found.
- Endpoint signing secrets are generated once, encrypted with AES-256-GCM using `ENDPOINT_ENCRYPTION_KEY`, and not included in ordinary endpoint responses.

## SSRF protection and rate limiting

Endpoint input validation allows HTTP/HTTPS URLs but rejects URL credentials, fragments, common local hostnames, non-public literal addresses, malformed URLs, and oversized values. Before connection, the delivery path resolves the hostname and rejects the destination if any answer is non-public. It pins the TCP connection to a validated numeric IP while preserving the hostname for HTTP Host and TLS verification. Redirects are followed manually and every destination is validated; environment proxy settings are disabled. Request and DNS work are bounded. The transport hook relies on constrained httpx/httpcore internals and fails closed if it cannot install the pinning backend.

PostgreSQL stores fixed-window counters using atomic upserts. Login limits are keyed by the direct TCP client IP; event ingestion limits are keyed by tenant ID. Defaults are 10 login attempts and 120 new event submissions per 60 seconds, configurable with `LOGIN_RATE_LIMIT_REQUESTS`, `EVENT_RATE_LIMIT_REQUESTS`, and `RATE_LIMIT_WINDOW_SECONDS`. Identity values are hashed before storage. If PostgreSQL cannot safely update a counter, the request fails closed with HTTP 503 and `Retry-After: 1`.

The application does not currently trust forwarded client-IP headers. The bundled Uvicorn commands disable proxy-header handling; deployments behind a reverse proxy need an explicit trusted-proxy policy before using IP-based login limits.

## Data model

| Table | Relationship and role |
|---|---|
| `users` | Tenant root for credentials and owned records. |
| `api_keys` | Belongs to a user; stores a key prefix/hash and revocation metadata. |
| `endpoints` | Belongs to a user; stores URL, event filter, active flag, and encrypted signing secret. |
| `events` | Belongs to a user; stores JSON payload, event type, status, and optional tenant-scoped idempotency key/fingerprint. |
| `deliveries` | Connects one event to one endpoint and user. `(event_id, endpoint_id)` is unique. Stores state, due time, lease, and replay generation. |
| `delivery_attempts` | Child of a delivery; unique attempt number with request timing and outcome fields. |
| `delivery_replays` | Tenant-scoped replay audit child of a delivery, including reason, source, authentication method, and optional idempotency key. |
| `rate_limit_counters` | Fixed-window counters indexed by scope and hashed identity. |

All primary keys are UUIDs and timestamps are timezone-aware. PostgreSQL migrations in `migrations/versions/` define the durable schema and constraints.

## Important decisions and limitations

- **PostgreSQL owns work state.** Celery and Redis move task identifiers; losing a message does not erase a delivery row. The periodic sweeper provides recovery without Celery autoretry.
- **Delivery is at least once.** Worker crashes and expired leases can result in a repeated HTTP request. Receivers should deduplicate using the stable delivery ID.
- **Attempts and retries are explicit.** One database row records each delivery attempt; one delivery status represents the dead-letter state. There is no separate dead-letter table.
- **Replay reuses delivery identity.** Replay preserves history and adds an audit row/generation rather than creating a new event-to-endpoint delivery.
- **There is no outbox table.** Initial task publication is best effort after the database commit; the sweeper repairs missing dispatches by scanning PostgreSQL.
- **Proxy trust is not configured.** Login rate limiting observes the direct peer address until a trusted-proxy policy is implemented.
- **Circuit breaking, secret rotation, and Phase 8 observability/polish are deferred.** No deployment workflow or production operations layer is included.
