# Database schema and ERD

This document describes the PostgreSQL schema defined by the SQLAlchemy models and Alembic revisions through `20261214_09` (head). PostgreSQL types are shown below; `?` means nullable. All table primary keys are UUIDs. Timestamps use `TIMESTAMP WITH TIME ZONE`. In the ERD, `VARCHAR` abbreviates `VARCHAR(n)`; the column inventories show exact lengths.

## Entity relationship diagram

```mermaid
erDiagram
    users ||--o{ api_keys : owns
    users ||--o{ endpoints : owns
    users ||--o{ events : submits
    users ||--o{ deliveries : tenant_scope
    events ||--o{ deliveries : fans_out_to
    endpoints ||--o{ deliveries : receives
    deliveries ||--o{ delivery_attempts : records
    deliveries ||--o{ delivery_replays : tenant_composite_fk
    users ||--o{ delivery_replays : requests
    api_keys o|--o{ delivery_replays : authenticates

    users {
        UUID id PK
        VARCHAR email UK
        VARCHAR password_hash
        BOOLEAN is_active
        TIMESTAMPTZ created_at
        TIMESTAMPTZ updated_at
    }
    api_keys {
        UUID id PK
        UUID user_id FK
        VARCHAR name
        VARCHAR prefix UK
        VARCHAR key_hash
        TIMESTAMPTZ created_at
        TIMESTAMPTZ last_used_at
        TIMESTAMPTZ revoked_at
    }
    endpoints {
        UUID id PK
        UUID user_id FK
        VARCHAR url
        VARCHAR name
        TEXT description
        JSONB event_types
        BOOLEAN is_active
        BYTEA signing_secret_encrypted
        TIMESTAMPTZ created_at
        TIMESTAMPTZ updated_at
    }
    events {
        UUID id PK
        UUID user_id FK
        VARCHAR event_type
        JSONB payload
        VARCHAR idempotency_key
        VARCHAR payload_hash
        VARCHAR status
        TIMESTAMPTZ created_at
    }
    deliveries {
        UUID id PK
        UUID event_id FK
        UUID endpoint_id FK
        UUID user_id FK
        VARCHAR status
        TIMESTAMPTZ next_attempt_at
        TIMESTAMPTZ lease_expires_at
        UUID lease_token
        INTEGER replay_count
        INTEGER attempt_base
        TIMESTAMPTZ last_replayed_at
        TIMESTAMPTZ created_at
        TIMESTAMPTZ updated_at
    }
    delivery_attempts {
        UUID id PK
        UUID delivery_id FK
        INTEGER attempt_number
        TIMESTAMPTZ started_at
        TIMESTAMPTZ completed_at
        INTEGER response_status_code
        FLOAT response_duration_ms
        VARCHAR error_category
        VARCHAR error_message
        VARCHAR outcome
        TIMESTAMPTZ created_at
    }
    delivery_replays {
        UUID id PK
        UUID delivery_id FK
        UUID user_id FK
        TIMESTAMPTZ requested_at
        VARCHAR previous_status
        INTEGER attempt_base
        VARCHAR reason
        VARCHAR idempotency_key
        VARCHAR source
        VARCHAR auth_method
        UUID api_key_id FK
    }
    rate_limit_counters {
        UUID id PK
        VARCHAR scope
        VARCHAR key_hash
        TIMESTAMPTZ window_start
        INTEGER request_count
    }
```

`delivery_replays` has a composite foreign key `(user_id, delivery_id)` to `deliveries(user_id, id)` in addition to its separate `user_id` foreign key to `users`. The composite constraint ensures the audit row's tenant matches the delivery's tenant. In the ERD, `tenant_composite_fk` identifies that relationship; `delivery_id` is part of the constraint and has no single-column FK. `rate_limit_counters` has no foreign keys or ORM relationships.

## Tables and columns

Types below reflect the PostgreSQL schema. `NULL` identifies nullable columns; other columns are `NOT NULL`.

### `users`

Tenant/account root. Other tenant-owned records reference this table.

| Column | Type | Nullability | Key/default |
|---|---|---|---|
| `id` | UUID | NOT NULL | PK |
| `email` | VARCHAR(254) | NOT NULL | UNIQUE |
| `password_hash` | VARCHAR(255) | NOT NULL | |
| `is_active` | BOOLEAN | NOT NULL | DEFAULT `true` |
| `created_at` | TIMESTAMPTZ | NOT NULL | DEFAULT `now()` |
| `updated_at` | TIMESTAMPTZ | NOT NULL | DEFAULT `now()` |

### `api_keys`

Tenant-owned API credentials. The stored hash and prefix identify a key without storing its raw value.

| Column | Type | Nullability | Key/default |
|---|---|---|---|
| `id` | UUID | NOT NULL | PK |
| `user_id` | UUID | NOT NULL | FK to `users.id` (`ON DELETE CASCADE`) |
| `name` | VARCHAR(100) | NOT NULL | |
| `prefix` | VARCHAR(12) | NOT NULL | UNIQUE |
| `key_hash` | VARCHAR(64) | NOT NULL | |
| `created_at` | TIMESTAMPTZ | NOT NULL | DEFAULT `now()` |
| `last_used_at` | TIMESTAMPTZ | NULL | |
| `revoked_at` | TIMESTAMPTZ | NULL | |

### `endpoints`

Tenant-owned webhook destinations. `event_types` is JSONB and may be null to match all event types; the encrypted signing secret is stored as binary data.

| Column | Type | Nullability | Key/default |
|---|---|---|---|
| `id` | UUID | NOT NULL | PK |
| `user_id` | UUID | NOT NULL | FK to `users.id` (`ON DELETE CASCADE`) |
| `url` | VARCHAR(2048) | NOT NULL | |
| `name` | VARCHAR(100) | NULL | |
| `description` | TEXT | NULL | |
| `event_types` | JSONB | NULL | |
| `is_active` | BOOLEAN | NOT NULL | DEFAULT `true` |
| `signing_secret_encrypted` | BYTEA | NOT NULL | |
| `created_at` | TIMESTAMPTZ | NOT NULL | DEFAULT `now()` |
| `updated_at` | TIMESTAMPTZ | NOT NULL | DEFAULT `now()` |

### `events`

Persisted tenant event submissions. The idempotency key and content fingerprint support tenant-scoped deduplication.

| Column | Type | Nullability | Key/default |
|---|---|---|---|
| `id` | UUID | NOT NULL | PK |
| `user_id` | UUID | NOT NULL | FK to `users.id` (`ON DELETE CASCADE`) |
| `event_type` | VARCHAR(255) | NOT NULL | |
| `payload` | JSONB | NOT NULL | |
| `idempotency_key` | VARCHAR(255) | NULL | |
| `payload_hash` | VARCHAR(64) | NOT NULL | |
| `status` | VARCHAR(20) | NOT NULL | DEFAULT `accepted` |
| `created_at` | TIMESTAMPTZ | NOT NULL | DEFAULT `now()` |

### `deliveries`

One persisted event-to-endpoint work item, scoped to a tenant. Lease fields coordinate workers; replay fields track replay generations and limits.

| Column | Type | Nullability | Key/default |
|---|---|---|---|
| `id` | UUID | NOT NULL | PK |
| `event_id` | UUID | NOT NULL | FK to `events.id` (`ON DELETE CASCADE`) |
| `endpoint_id` | UUID | NOT NULL | FK to `endpoints.id` (`ON DELETE CASCADE`) |
| `user_id` | UUID | NOT NULL | FK to `users.id` (`ON DELETE CASCADE`) |
| `status` | VARCHAR(20) | NOT NULL | DEFAULT `pending` |
| `next_attempt_at` | TIMESTAMPTZ | NULL | DEFAULT `now()` |
| `lease_expires_at` | TIMESTAMPTZ | NULL | |
| `lease_token` | UUID | NULL | |
| `replay_count` | INTEGER | NOT NULL | DEFAULT `0` |
| `attempt_base` | INTEGER | NOT NULL | DEFAULT `0` |
| `last_replayed_at` | TIMESTAMPTZ | NULL | |
| `created_at` | TIMESTAMPTZ | NOT NULL | DEFAULT `now()` |
| `updated_at` | TIMESTAMPTZ | NOT NULL | DEFAULT `now()` |

### `delivery_attempts`

One row per outbound delivery attempt, including timing, HTTP result, outcome, and safe error fields.

| Column | Type | Nullability | Key/default |
|---|---|---|---|
| `id` | UUID | NOT NULL | PK |
| `delivery_id` | UUID | NOT NULL | FK to `deliveries.id` (`ON DELETE CASCADE`) |
| `attempt_number` | INTEGER | NOT NULL | |
| `started_at` | TIMESTAMPTZ | NOT NULL | DEFAULT `now()` |
| `completed_at` | TIMESTAMPTZ | NULL | |
| `response_status_code` | INTEGER | NULL | |
| `response_duration_ms` | FLOAT | NULL | |
| `error_category` | VARCHAR(50) | NULL | |
| `error_message` | VARCHAR(255) | NULL | |
| `outcome` | VARCHAR(32) | NOT NULL | DEFAULT `in_progress` |
| `created_at` | TIMESTAMPTZ | NOT NULL | DEFAULT `now()` |

### `delivery_replays`

Audit record for a requested replay. It records tenant and delivery identity, prior state, replay attempt base, reason, request source, authentication method, and optionally the API key used.

| Column | Type | Nullability | Key/default |
|---|---|---|---|
| `id` | UUID | NOT NULL | PK |
| `delivery_id` | UUID | NOT NULL | Part of composite FK to `deliveries(user_id, id)` |
| `user_id` | UUID | NOT NULL | FK to `users.id`; part of composite delivery FK |
| `requested_at` | TIMESTAMPTZ | NOT NULL | DEFAULT `now()` |
| `previous_status` | VARCHAR(20) | NOT NULL | |
| `attempt_base` | INTEGER | NOT NULL | |
| `reason` | VARCHAR(255) | NOT NULL | |
| `idempotency_key` | VARCHAR(255) | NULL | |
| `source` | VARCHAR(32) | NOT NULL | |
| `auth_method` | VARCHAR(32) | NOT NULL | |
| `api_key_id` | UUID | NULL | FK to `api_keys.id` (`ON DELETE SET NULL`) |

### `rate_limit_counters`

PostgreSQL fixed-window rate-limit counter keyed by a scope and hashed identity. This table is independent of a user row; for example, login counters use a hashed direct client IP.

| Column | Type | Nullability | Key/default |
|---|---|---|---|
| `id` | UUID | NOT NULL | PK |
| `scope` | VARCHAR(16) | NOT NULL | |
| `key_hash` | VARCHAR(64) | NOT NULL | |
| `window_start` | TIMESTAMPTZ | NOT NULL | |
| `request_count` | INTEGER | NOT NULL | |

## Foreign keys and ORM relationships

| Child table / column(s) | Referenced table / column(s) | Delete behavior |
|---|---|---|
| `api_keys.user_id` | `users.id` | CASCADE |
| `endpoints.user_id` | `users.id` | CASCADE |
| `events.user_id` | `users.id` | CASCADE |
| `deliveries.event_id` | `events.id` | CASCADE |
| `deliveries.endpoint_id` | `endpoints.id` | CASCADE |
| `deliveries.user_id` | `users.id` | CASCADE |
| `delivery_attempts.delivery_id` | `deliveries.id` | CASCADE |
| `delivery_replays.user_id` | `users.id` | CASCADE |
| `delivery_replays.(user_id, delivery_id)` | `deliveries.(user_id, id)` | CASCADE |
| `delivery_replays.api_key_id` | `api_keys.id` | SET NULL |

The SQLAlchemy models explicitly declare ORM `relationship()` properties only between `Delivery` and its `attempts`, and `Delivery` and its `replays`. Other connections shown here are database foreign keys; the corresponding routes and services query by IDs and tenant ownership rather than declaring ORM navigation properties. No relationship is declared for `rate_limit_counters`.

## Indexes and constraints

Indexes below are the explicit indexes and uniqueness constraints from the model metadata and Alembic revisions. PostgreSQL also creates backing unique indexes for primary-key and unique constraints.

| Table | Index or constraint | Columns / condition |
|---|---|---|
| `users` | `uq_users_email` (unique) | `email` |
| `api_keys` | `uq_api_keys_prefix` (unique) | `prefix` |
| `api_keys` | `ix_api_keys_user_id` | `user_id` |
| `api_keys` | `ix_api_keys_prefix` | `prefix` |
| `endpoints` | `ix_endpoints_user_id_active` | `user_id, is_active` |
| `events` | `uq_events_user_id` (unique) | `user_id, idempotency_key` |
| `events` | `ix_events_user_id_created_at` | `user_id, created_at` |
| `deliveries` | `uq_deliveries_event_id` (unique) | `event_id, endpoint_id` |
| `deliveries` | `uq_deliveries_user_id_id` (unique) | `user_id, id` |
| `deliveries` | `ix_deliveries_user_id_status` | `user_id, status` |
| `deliveries` | `ix_deliveries_status_next_attempt_at` | `status, next_attempt_at` |
| `deliveries` | `ix_deliveries_user_id_created_at` | `user_id, created_at, id` |
| `deliveries` | `ix_deliveries_user_id_status_created_at` | `user_id, status, created_at` |
| `delivery_attempts` | `uq_delivery_attempts_delivery_id` (unique) | `delivery_id, attempt_number` |
| `delivery_attempts` | `ix_delivery_attempts_delivery_id_created_at` | `delivery_id, created_at` |
| `delivery_replays` | `ix_delivery_replays_user_id_created_at` | `user_id, requested_at, id` |
| `delivery_replays` | `ix_delivery_replays_delivery_id_created_at` | `delivery_id, requested_at` |
| `delivery_replays` | `ix_delivery_replays_delivery_id_idempotency_key` (partial unique) | `delivery_id, idempotency_key` where `idempotency_key IS NOT NULL` |
| `rate_limit_counters` | `uq_rate_limit_scope_key` (unique) | `scope, key_hash` |

Additional check constraints enforce the delivery status set (`pending`, `retrying`, `succeeded`, `dead`), paired nullability of lease token and expiry, nonnegative replay count and attempt base, and consistency between replay count and `last_replayed_at`. Delivery attempt numbers must be positive. Nullable event idempotency keys are unique per user when supplied; PostgreSQL allows multiple null values in this unique constraint.

## How ingestion and delivery use the schema

Event ingestion writes an `events` row and creates a `deliveries` row for each active endpoint belonging to the same user whose event filter matches. Those writes occur in one transaction; `(event_id, endpoint_id)` prevents duplicate work rows for the same event and destination. Event idempotency is tenant-scoped by `(user_id, idempotency_key)`.

Workers claim due `deliveries` rows, send the signed request, and persist a `delivery_attempts` row for each try while updating delivery status, due time, and lease fields. Replay changes an existing delivery's state and records the request in `delivery_replays`; it does not create a new event-to-endpoint row. Rate-limit requests are counted separately in `rate_limit_counters` using scope and hashed identity.
