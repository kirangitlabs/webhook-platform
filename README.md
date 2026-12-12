# Webhook Platform

A multi-tenant webhook API. Phases 1-3 provide the foundation, authentication, endpoint management, and event ingestion; Phase 4 sends signed HTTP deliveries through Celery and records each delivery attempt.

## Stack and run

Python 3.12, FastAPI, Pydantic v2, SQLAlchemy 2, PostgreSQL 16, Redis 7, Celery, and Alembic. Copy `.env.example` to `.env`, set a unique `SECRET_KEY`, then run `docker compose up --build`. The API listens on port 8000.

Generate a signing key with:

```sh
python -c "import secrets; print(secrets.token_urlsafe(64))"
```

Generate a separate endpoint encryption key with:

```sh
python -c "import base64,secrets; print(base64.urlsafe_b64encode(secrets.token_bytes(32)).decode())"
```

Set this value as `ENDPOINT_ENCRYPTION_KEY`. It is a dedicated AES-256-GCM key and must not equal `SECRET_KEY`. Endpoint signing secrets are encrypted in PostgreSQL and returned only by endpoint creation. Losing or changing this key makes existing endpoint secrets undecryptable; restore the original key from your secret manager backup before starting the application. The app fails startup if the key is missing or invalid.

`ACCESS_TOKEN_EXPIRE_MINUTES` controls JWT lifetime (default: 30). The app rejects short or example `SECRET_KEY` values outside development and test environments. `TEST_DATABASE_URL` must point to a separate PostgreSQL database reserved for tests; never use the development database for destructive migration checks.

## Authentication API

- `POST /v1/auth/register` — register with email and a password of at least 10 characters.
- `POST /v1/auth/login` — exchange credentials for a bearer access token.
- `GET /v1/auth/me` — return the authenticated user.

```sh
curl -X POST http://localhost:8000/v1/auth/register \
  -H 'Content-Type: application/json' \
  -d '{"email":"<EMAIL>","password":"<PASSWORD>"}'

curl -X POST http://localhost:8000/v1/auth/login \
  -H 'Content-Type: application/json' \
  -d '{"email":"<EMAIL>","password":"<PASSWORD>"}'

curl http://localhost:8000/v1/auth/me \
  -H 'Authorization: Bearer <ACCESS_TOKEN>'
```

## API keys

- `POST /v1/api-keys` — create a named API key. Its raw value is returned once.
- `GET /v1/api-keys` — list keys owned by the bearer-authenticated user.
- `DELETE /v1/api-keys/<KEY_ID>` — revoke a key; repeated revocation is safe.
- `GET /v1/api-key/whoami` — diagnostic endpoint that confirms the user and key ID for `X-API-Key` authentication.

```sh
curl -X POST http://localhost:8000/v1/api-keys \
  -H 'Authorization: Bearer <ACCESS_TOKEN>' \
  -H 'Content-Type: application/json' \
  -d '{"name":"<KEY_NAME>"}'

curl http://localhost:8000/v1/api-key/whoami \
  -H 'X-API-Key: <RAW_API_KEY>'
```

## Database, tests, and lint

Run migrations with `alembic upgrade head`. Run `alembic downgrade base` only against a disposable database. Set `TEST_DATABASE_URL` to that separate test database before running `pytest --cov=app`; the integration fixture applies migrations and rolls each test back. Run `ruff check .` and `ruff format --check .` for lint and formatting checks.

## Security decisions

- Passwords use Argon2 because it is a password hashing function designed to make offline guessing expensive.
- API keys contain high-entropy random secrets, so SHA-256 gives a fast, fixed-length digest for lookup verification without storing the raw key.
- Cross-tenant key access returns 404 so the API does not disclose whether another user's key exists.

Passwords, JWTs, raw API keys, and signing secrets are never written to application logs.

## Endpoints and events

- `POST /v1/endpoints` creates an endpoint; its signing secret is returned once. `GET /v1/endpoints`, `GET /v1/endpoints/<ID>`, `PATCH /v1/endpoints/<ID>`, and `DELETE /v1/endpoints/<ID>` manage only the authenticated user's endpoints. Delete deactivates the endpoint.
- `POST /v1/events` accepts an `event_type` and object `payload`, persists the event and one pending delivery per active matching endpoint, and returns `202`. An optional `Idempotency-Key` is unique per tenant. Repeating the key with an identical request returns the existing event with `200`; reusing it for different content returns `409`.
- Endpoint subscriptions are `event_types`; `null` means subscribe to all event types. Event payloads are limited by `EVENT_PAYLOAD_MAX_BYTES` (default 262144, maximum 1048576).

Endpoint URL checks require HTTP or HTTPS and reject credentials, fragments, local hostnames, and non-public literal IP addresses. DNS resolution/rebinding and other advanced SSRF defenses are deferred to Phase 7; only register trusted destination URLs.

## Delivery engine

Newly committed deliveries are queued to Celery's `webhooks` queue. The worker sends the event JSON and signs those exact bytes with `X-Webhook-Signature: t=<unix>,v1=<hmac_sha256(secret, "<t>.<raw_body>")>`. Each outgoing attempt is stored in `delivery_attempts` with its number, start/completion timestamps, response code or safe error category, duration, and outcome. The worker skips rows that are not `pending`, preventing duplicate task messages from repeating an active or successful POST. Failed attempts remain `retrying`; scheduled retries, attempt limits, and dead-letter transitions are Phase 5 work.

## Local mock webhook receiver

For development, start the isolated Compose receiver with `docker compose --profile dev up -d mock-receiver`. It binds the host port on loopback only. Configure a test endpoint in the API to POST to `http://mock-receiver:9000/webhook`; inspect captured method, headers, and JSON at `http://127.0.0.1:9000/requests`. Set `MOCK_RECEIVER_STATUS_CODE` to simulate responses such as 200 or 503, and `MOCK_RECEIVER_DELAY_SECONDS` to simulate a slow receiver. The profile is opt-in and is not started by the production Compose command.

Alternatively, run `python tools/mock_receiver.py --port 9001 --status-code 200` directly on the host; this standalone mode defaults to binding `127.0.0.1`.
