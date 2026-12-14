# Webhook Platform demo guide (Windows)

This walkthrough uses the routes and schemas implemented by the application. Values in angle brackets, such as `<ACCESS_TOKEN>` and `<PUBLIC_RECEIVER_URL>`, are placeholders. Replace them in your local PowerShell session; do not paste real credentials into issues, chat, or source control.

## 1. Prerequisites and local setup

Install Docker Desktop with Docker Compose v2 and Python 3.12. Open PowerShell in the repository directory. The Python virtual environment is used for the automated test suite; the API, PostgreSQL, Redis, worker, and Beat run in Compose.

Copy the example settings file and create the test tools environment:

```powershell
Copy-Item .env.example .env
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -e ".[dev]"
```

Configure local development secrets in `.env` using a private editor. Replace the example `SECRET_KEY` and `ENDPOINT_ENCRYPTION_KEY` values with distinct generated values; keep the encryption key stable while endpoints using it exist. Do not share `.env` or paste credentials into terminal transcripts. Compose reads this file automatically.

If PowerShell blocks virtual environment activation, run this in the current PowerShell window and activate again:

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
```

## 2. Start PostgreSQL and Redis, migrate, then start the API and workers

Start the database and broker and wait for their Compose health checks:

```powershell
docker compose up -d postgres redis
docker compose ps
```

Apply the current Alembic migrations before starting the API:

```powershell
docker compose run --rm api alembic upgrade head
```

Start the API, Celery worker, and one Celery Beat instance:

```powershell
docker compose up --build -d api worker beat
docker compose ps
Invoke-RestMethod -Method Get -Uri "http://localhost:8000/health/ready"
```

Readiness returns `{"status":"ready"}` when the API can reach both PostgreSQL and Redis. The API is published on `127.0.0.1:8000`. Beat schedules the PostgreSQL delivery sweeper every 10 seconds; run one Beat instance. Compose uses named database and Beat schedule volumes, so `docker compose down` retains them unless `--volumes` is supplied.

The development Compose defaults create PostgreSQL database/user/password `webhook`. If you changed the Compose database settings, use your configured database user in the test database command below.

## 3. Register a user and log in

The registration request requires a valid email and a password of 10 to 1,024 characters. This generates a unique demo email for repeatable local runs and prompts for a local demo password:

```powershell
$baseUrl = "http://localhost:8000"
$email = "demo-$([guid]::NewGuid().ToString('N'))@example.com"
$password = Read-Host "Enter a local demo password (10+ characters)"
$registerBody = @{ email = $email; password = $password } | ConvertTo-Json -Compress
$user = Invoke-RestMethod -Method Post -Uri "$baseUrl/v1/auth/register" -ContentType "application/json" -Body $registerBody
$user
```

`POST /v1/auth/register` returns HTTP 201. Its response contains only `id` and `email`:

```json
{
  "id": "<USER_UUID>",
  "email": "<GENERATED_DEMO_EMAIL>"
}
```

Log in with the same email and password. The JWT expires after 30 minutes by default (`ACCESS_TOKEN_EXPIRE_MINUTES` can change this):

```powershell
$loginBody = @{ email = $email; password = $password } | ConvertTo-Json -Compress
$login = Invoke-RestMethod -Method Post -Uri "$baseUrl/v1/auth/login" -ContentType "application/json" -Body $loginBody
$token = $login.access_token
$jwtHeaders = @{ Authorization = "Bearer $token" }
```

The response shape is `access_token`, `token_type` (`bearer`), and `expires_in` in seconds. The token value is a credential; keep it in the current session and do not print or share it.

```json
{
  "access_token": "<ACCESS_TOKEN>",
  "token_type": "bearer",
  "expires_in": 1800
}
```

## 4. Create and use an API key

API key creation requires a JWT. The raw key is returned once, so capture it in a variable without printing the response:

```powershell
$keyBody = @{ name = "local demo key" } | ConvertTo-Json -Compress
$keyResponse = Invoke-RestMethod -Method Post -Uri "$baseUrl/v1/api-keys" -Headers $jwtHeaders -ContentType "application/json" -Body $keyBody
$apiKey = $keyResponse.key
$keyId = $keyResponse.id
```

The HTTP 201 response includes `id`, `name`, `prefix`, `key`, and `created_at`. The raw `key` is not returned by the list route and cannot be retrieved later. Use the key in the API-key-only diagnostic route:

```json
{
  "id": "<API_KEY_UUID>",
  "name": "local demo key",
  "prefix": "<KEY_PREFIX>",
  "key": "<ONE_TIME_API_KEY>",
  "created_at": "<UTC_TIMESTAMP>"
}
```

```powershell
$apiKeyHeaders = @{ "X-API-Key" = $apiKey }
Invoke-RestMethod -Method Get -Uri "$baseUrl/v1/api-key/whoami" -Headers $apiKeyHeaders
```

That response contains `user_id` and `api_key_id`. API keys also authenticate delivery log and replay routes; account management, endpoint management, and event ingestion require a JWT. To revoke the demo key later, use `DELETE /v1/api-keys/{key_id}` with the JWT.

## 5. Register a webhook endpoint

Use a publicly reachable HTTP or HTTPS receiver URL that you control. Registration rejects URL credentials, fragments, common local hostnames, and non-public literal IP addresses. Before delivery, the application resolves the hostname and rejects the destination if any answer is non-public. Do not put credentials or fragments in the URL.

```powershell
$receiverUrl = Read-Host "Enter your public HTTPS webhook receiver URL"
$endpointBody = @{
    url = $receiverUrl
    name = "PowerShell demo receiver"
    event_types = @("demo.created")
} | ConvertTo-Json -Depth 5 -Compress
$endpoint = Invoke-RestMethod -Method Post -Uri "$baseUrl/v1/endpoints" -Headers $jwtHeaders -ContentType "application/json" -Body $endpointBody
$endpointId = $endpoint.id
```

`POST /v1/endpoints` returns HTTP 201. Its response has the public endpoint fields plus `signing_secret`, for example:

```json
{
  "id": "<ENDPOINT_UUID>",
  "url": "<PUBLIC_RECEIVER_URL>",
  "name": "PowerShell demo receiver",
  "description": null,
  "event_types": ["demo.created"],
  "is_active": true,
  "created_at": "<UTC_TIMESTAMP>",
  "updated_at": "<UTC_TIMESTAMP>",
  "signing_secret": "<ONE_TIME_SIGNING_SECRET>"
}
```

The signing secret is shown only in the creation response. Store it securely if your receiver will verify signatures. Ordinary endpoint responses do not include it.

## 6. Send an event and follow delivery lifecycle

Send an event whose type matches the endpoint subscription. `payload` must be a JSON object and defaults to a maximum serialized size of 262,144 bytes. The `Idempotency-Key` is optional and scoped to your user.

```powershell
$eventBody = @{
    event_type = "demo.created"
    payload = @{ demo_id = "demo-001"; source = "powershell" }
} | ConvertTo-Json -Depth 5 -Compress
$eventHeaders = $jwtHeaders.Clone()
$eventHeaders["Idempotency-Key"] = "demo-event-001"
$event = Invoke-RestMethod -Method Post -Uri "$baseUrl/v1/events" -Headers $eventHeaders -ContentType "application/json" -Body $eventBody
$event
```

A new event returns HTTP 202 with `id`, `status`, and `pending_deliveries`. The API commits the event and matching pending delivery rows together, then attempts to enqueue delivery tasks. Redis/Celery is transport; PostgreSQL stores the durable work. A successful receiver response in the 2xx range marks the delivery `succeeded`.

```json
{
  "id": "<EVENT_UUID>",
  "status": "accepted",
  "pending_deliveries": 1
}
```

Repeating the same key with the same event content returns the existing result with HTTP 200. Reusing it with different content returns HTTP 409. Endpoints with `event_types: null` match all event types; otherwise the event type must be in the endpoint's list.

## 7. View delivery logs and attempt history

Delivery list, detail, and attempt routes accept either the JWT or `X-API-Key`. Use the JWT here:

```powershell
$deliveries = Invoke-RestMethod -Method Get -Uri "$baseUrl/v1/deliveries?event_type=demo.created&limit=25" -Headers $jwtHeaders
$deliveries.items
```

The list response contains `items` and `next_cursor`. Each item includes delivery/event/endpoint identifiers, event type, endpoint name, status, attempt count, replay count, last-attempt summary, next due time, and creation time. The cursor is opaque; pass it as the `cursor` query parameter to fetch the next page. Supported filters also include repeatable `status`, `endpoint_id`, `event_id`, `created_from`, and `created_to`; `limit` is 1 through 100.

An illustrative item after one retryable HTTP failure has this shape:

```json
{
  "items": [
    {
      "id": "<DELIVERY_UUID>",
      "event_id": "<EVENT_UUID>",
      "event_type": "demo.created",
      "endpoint_id": "<ENDPOINT_UUID>",
      "endpoint_name": "PowerShell demo receiver",
      "status": "retrying",
      "attempt_count": 1,
      "replay_count": 0,
      "last_attempt": {
        "attempt_number": 1,
        "outcome": "http_error",
        "http_status": 503,
        "error_category": "http_error",
        "completed_at": "<UTC_TIMESTAMP>"
      },
      "next_attempt_at": "<UTC_TIMESTAMP>",
      "created_at": "<UTC_TIMESTAMP>"
    }
  ],
  "next_cursor": null
}
```

Select a delivery and inspect its detail and attempts:

```powershell
$deliveryId = $deliveries.items[0].id
Invoke-RestMethod -Method Get -Uri "$baseUrl/v1/deliveries/$deliveryId" -Headers $jwtHeaders
Invoke-RestMethod -Method Get -Uri "$baseUrl/v1/deliveries/$deliveryId/attempts" -Headers $jwtHeaders
```

Detail adds `updated_at` and `in_flight`. Attempt history is oldest first and returns an `items` array with `attempt_number`, `replay_generation`, `outcome`, `http_status`, `error_category`, redacted `error_message`, `started_at`, `completed_at`, and `duration_ms`. These responses omit the event payload, endpoint URL, signing secret, and lease token.

For example, the attempt response wrapper is:

```json
{
  "items": [
    {
      "attempt_number": 1,
      "replay_generation": 0,
      "outcome": "http_error",
      "http_status": 503,
      "error_category": "http_error",
      "error_message": "HTTP status 503",
      "started_at": "<UTC_TIMESTAMP>",
      "completed_at": "<UTC_TIMESTAMP>",
      "duration_ms": 24.5
    }
  ]
}
```

## 8. Demonstrate a failure and automatic retry

To demonstrate retries, use a public receiver you control that can return HTTP 503 for one request and then return 2xx. The delivery policy retries timeouts, connection errors, HTTP 408, 425, 429, and 5xx responses. Other HTTP response codes are terminal. The retry delay uses equal jitter: the first retry is scheduled about 15–30 seconds after the failed attempt, with the backoff cap doubling up to one hour. There are at most eight attempts per delivery generation. Celery Beat and the worker must both be running for sweeper-based recovery and scheduled work.

After sending the event, poll the delivery list until the state changes from `pending`/`retrying` to `succeeded`, or inspect its attempts to see the HTTP 503 followed by a successful attempt. The exact timing varies because retry delay includes jitter.

The optional Compose `mock-receiver` can be started with `docker compose --profile dev up -d mock-receiver`; its status code, delay, and `Retry-After` are configurable. It is bound to host loopback and resolves to a non-public address from the application container, which the implemented SSRF checks reject as a delivery destination. It therefore cannot be used for an end-to-end delivery through this application. The repository does not include a public, externally reachable receiver that can be toggled between 503 and 2xx, so that part of the demo requires your own public test receiver.

## 9. Replay a terminal delivery

Replay is available only for an existing `succeeded` or `dead` delivery with no active lease. For the failure demo, wait until the delivery is `dead` (for example, after all eight attempts fail) before replaying. Defaults allow up to five replays per delivery, with a 60-second cooldown between replay requests for that delivery and a tenant quota of 20 requests per 3,600-second window.

```powershell
$replayBody = @{ reason = "Demo receiver is available again" } | ConvertTo-Json -Compress
$replayHeaders = $jwtHeaders.Clone()
$replayHeaders["Idempotency-Key"] = "demo-replay-001"
$replay = Invoke-RestMethod -Method Post -Uri "$baseUrl/v1/deliveries/$deliveryId/replay" -Headers $replayHeaders -ContentType "application/json" -Body $replayBody
$replay
```

An accepted request returns HTTP 202 with `replay_id`, `delivery_id`, `status: "accepted"`, `requested_at`, and `attempt_base`. The service records the replay, returns the existing delivery to `pending`, commits, and attempts to enqueue it. Attempt numbering continues across replays; `attempt_base` identifies the prior attempt boundary. A non-terminal/ineligible delivery returns a conflict; an unknown or cross-tenant delivery is not found; tenant quota exhaustion returns HTTP 429. A matching idempotency key and reason returns the existing accepted result.

```json
{
  "replay_id": "<REPLAY_UUID>",
  "delivery_id": "<DELIVERY_UUID>",
  "status": "accepted",
  "requested_at": "<UTC_TIMESTAMP>",
  "attempt_base": 8
}
```

## 10. Run the automated test suite

Create a separate test database once. The command below uses the default local Compose database user; substitute the database username if you customized it:

```powershell
docker compose exec -T postgres psql -U webhook -d postgres -c "CREATE DATABASE webhook_test;"
```

From the activated Python 3.12 virtual environment, point host-side tools to the Compose ports and run pytest. These shell values override the Compose-hostname URLs from `.env` for this PowerShell window; use your own local database credentials if you changed the Compose defaults.

```powershell
$env:DATABASE_URL = "postgresql+psycopg://webhook:webhook@localhost:5432/webhook"
$env:TEST_DATABASE_URL = "postgresql+psycopg://webhook:webhook@localhost:5432/webhook_test"
$env:REDIS_URL = "redis://localhost:6379/0"
python -m pytest
```

The integration fixture checks that `TEST_DATABASE_URL` names a different database from `DATABASE_URL` and applies migrations to the test database. Keep it pointed at the disposable `webhook_test` database, never the development database.

## Troubleshooting

- **`/health/ready` is unavailable:** check `docker compose ps` and `docker compose logs api postgres redis`. Readiness requires PostgreSQL and Redis, not just a running API process.
- **API startup or endpoint creation reports a missing/invalid encryption key:** configure a valid, distinct `ENDPOINT_ENCRYPTION_KEY` in your private local settings, then recreate the API/worker containers with `docker compose up --build -d api worker beat`.
- **The API reports a database connection or missing-table error:** ensure PostgreSQL is healthy and run `docker compose run --rm api alembic upgrade head` before starting or using the API.
- **Login returns 401:** verify the submitted email and password; registration lowercases/normalizes the email. A JWT expires after its configured lifetime, so log in again.
- **Registration returns 409:** that email is already registered. Generate a new local demo address or log in to the existing account.
- **Event ingestion creates zero deliveries:** verify the endpoint is active and its `event_types` is null or includes the exact event type.
- **A receiver is rejected:** destinations must use HTTP/HTTPS and resolve only to public addresses; localhost, private network addresses, URL credentials, and fragments are not valid delivery targets. Redirect destinations are checked too.
- **A delivery remains `retrying`:** retries are scheduled with jitter rather than immediately. Check attempt history and ensure both worker and Beat are running. After eight attempts in a generation, a retryable failure becomes `dead`.
- **Replay returns 409 or 429:** only terminal deliveries without an active lease are eligible; observe the per-delivery cooldown/limit and tenant quota.
- **A port is already in use:** free host port 5432, 6379, 8000, or 9000. Compose exposes `API_PORT` and `MOCK_RECEIVER_PORT` for the API and mock receiver host ports; PostgreSQL and Redis host port mappings are fixed in `docker-compose.yml`. Published ports bind to loopback.
- **Tests cannot connect:** ensure the test database exists, PostgreSQL is healthy, the virtual environment is activated, and `DATABASE_URL`/`TEST_DATABASE_URL` use `localhost` from host-side PowerShell. Never point the test URL at the development database.

For API schemas and interactive requests, open [Swagger UI](http://localhost:8000/docs). For the component and retry design, see [the architecture guide](architecture.md) and [the database ERD](database-erd.md).
