# ResQGrid

[![CI](https://github.com/arsalaandar/resqgrid-backend/actions/workflows/ci.yml/badge.svg)](https://github.com/arsalaandar/resqgrid-backend/actions/workflows/ci.yml)

ResQGrid is the backend for an emergency incident reporting platform for Jammu & Kashmir. Citizens and field officials report incidents with a location, camera photographs and an optional voice message, officials review what happens in their area, and admins manage staff accounts. Public pages also show official NDMA SACHET alerts and the J&K Traffic Police road advisory. A later milestone shares incidents with an external Decision Support System (DSS).

The API is built with FastAPI and PostgreSQL. A React and TypeScript web frontend ([resqgrid-frontend](https://github.com/arsalaandar/resqgrid-frontend), separate repository) uses this API, and an Android app that wraps it is planned; this repository contains only the backend. The project is also a hands-on exercise in production-style backend engineering: security, testing, CI, observability, capacity planning and deployment.

> **Status:** authentication (SMS OTP through Fast2SMS for citizens, password for staff), role-based access control, incident reporting with camera-verified photos, voice messages, retry-safe report submission, a staff workflow (status changes, notes, account management), official alert and road advisory feeds, structured logs, health checks, Prometheus metrics, a Grafana dashboard and alert rules are implemented. About 470 automated tests run against a real PostgreSQL database in CI. The API runs with `APP_ENV=production` on AWS (EC2, RDS PostgreSQL, Redis, Caddy for HTTPS) behind a Vercel-hosted frontend; see [Production deployment (AWS)](#production-deployment-aws). It is a portfolio and demonstration project, not an official service. See [Known limitations](#known-limitations) and [Roadmap](#roadmap).

> **Disclaimer:** ResQGrid is a demonstration project and is not affiliated with any government body. In an emergency, call 112.

## Contents

- [Technology stack](#technology-stack)
- [Quick start](#quick-start)
- [Configuration](#configuration)
- [Project structure](#project-structure)
- [What is implemented](#what-is-implemented)
- [API endpoints](#api-endpoints)
- [Roles and permissions](#roles-and-permissions)
- [Incident lifecycle](#incident-lifecycle)
- [Rate limiting](#rate-limiting)
- [Database and migrations](#database-and-migrations)
- [Observability](#observability)
- [Testing and CI](#testing-and-ci)
- [Load testing](#load-testing)
- [Scripts](#scripts)
- [Production deployment (AWS)](#production-deployment-aws)
- [Deployment notes](#deployment-notes)
- [Development workflow](#development-workflow)
- [Security design](#security-design)
- [Known limitations](#known-limitations)
- [Roadmap](#roadmap)
- [Change log](#change-log)
- [Maintaining this README](#maintaining-this-readme)

## Technology stack

| Area | Technology |
|---|---|
| API | FastAPI on Python 3.13 |
| Database | PostgreSQL 16, SQLAlchemy 2, Alembic migrations |
| Authentication | JWT access tokens and opaque, rotating refresh tokens |
| Password hashing | `pwdlib` with Argon2id |
| OTP delivery | Fast2SMS for Indian numbers; a console provider for development |
| Uploads | Pillow for photos; voice messages stored as validated audio files |
| Rate limiting | SlowAPI (in-memory in development, Redis in production) |
| Official data | NDMA SACHET alert feed, J&K Traffic Police road advisory PDF (`pypdf`, extractive text only, no AI) |
| Observability | Structured JSON logs, Prometheus metrics, Grafana dashboard, Prometheus alert rules |
| Packaging | `uv` with a committed `uv.lock` |
| Tests and lint | pytest, pytest-asyncio, httpx, Ruff, promtool (alert rules) |
| CI | GitHub Actions, Dependabot |
| Production hosting | AWS EC2 (Docker Compose), RDS PostgreSQL 16, Redis 7 container, Caddy reverse proxy with automatic HTTPS; frontend on Vercel |

## Quick start

You need Python 3.13, [uv](https://docs.astral.sh/uv/), and Docker (for PostgreSQL).

```powershell
git clone https://github.com/arsalaandar/resqgrid-backend.git
cd resqgrid-backend

# 1. Install the exact locked dependencies into .venv
uv sync
.\.venv\Scripts\Activate.ps1

# 2. Configure the environment
Copy-Item .env.example .env
# Edit .env: set real values (see Configuration below)

# 3. Start PostgreSQL (bound to 127.0.0.1 only)
docker compose up -d

# 4. Create the schema
alembic upgrade head

# 5. Create the first SUPER_ADMIN (prompts for phone and password)
python -m scripts.bootstrap_super_admin

# 6. Run the API
python -m uvicorn app.main:app --reload
```

Open `http://127.0.0.1:8000/docs` for the interactive API documentation.

Without activating the environment, prefix commands with `uv run`, for example `uv run pytest`.

To run the API in Docker instead, as the load tests do, use `docker compose --profile app up -d --build`. It builds the image, applies migrations and starts the API on `127.0.0.1:8000`, limited to 1 CPU and 512 MB. If a container from an earlier build is still running, it holds port 8000 and serves old code; stop it first.

Logs are JSON lines by default. For easier reading in a terminal, add `LOG_FORMAT=text` to `.env`. To run the monitoring stack (Prometheus and Grafana), see [Observability](#observability).

## Configuration

Settings are read from environment variables or a local `.env` file, which is ignored by Git. Copy `.env.example` as a starting point and **never commit real secrets**. Generate secrets with:

```powershell
python -c "import secrets; print(secrets.token_urlsafe(48))"
```

| Variable | Default | Purpose |
|---|---|---|
| `DATABASE_URL` | required | Application database (`postgresql+psycopg://...`) |
| `TEST_DATABASE_URL` | none | Test database. Must be named `resqgrid_test` |
| `APP_ENV` | `development` | `development`, `testing`, `staging` or `production` |
| `JWT_SECRET_KEY` | required | Signs access tokens. At least 32 characters |
| `JWT_ACCESS_TOKEN_EXPIRE_MINUTES` | `15` | Access token lifetime |
| `JWT_ISSUER` / `JWT_AUDIENCE` | `resqgrid-api` / `resqgrid-mobile` | Token claims checked on every request |
| `JWT_REFRESH_TOKEN_EXPIRE_DAYS` | `7` | Lifetime of one refresh token |
| `JWT_SESSION_ABSOLUTE_EXPIRE_DAYS` | `30` | Maximum session age, however often it is refreshed |
| `OTP_PROVIDER` | `console` | OTP delivery provider: `console` (development only) or `fast2sms` (Indian +91 numbers) |
| `FAST2SMS_API_KEY` | none | Required when `OTP_PROVIDER=fast2sms`. Keep it out of git |
| `OTP_HMAC_SECRET` | required | Keys the OTP verifier. At least 32 characters and different from the JWT secret |
| `OTP_TTL_SECONDS` | `300` | OTP validity |
| `OTP_MAX_ATTEMPTS` | `5` | Wrong guesses allowed per OTP |
| `OTP_RESEND_COOLDOWN_SECONDS` | `60` | Minimum gap between OTPs for one phone number |
| `OTP_MAX_REQUESTS_PER_HOUR` / `_PER_DAY` | `5` / `10` | Per-phone OTP request caps |
| `RATE_LIMIT_STORAGE_URI` | `memory://` | Use `redis://host:6379/0` in staging and production |
| `DB_POOL_SIZE` / `DB_MAX_OVERFLOW` | `10` / `20` | Connection pool sizing |
| `MAX_CONCURRENT_REQUESTS` / `REQUEST_QUEUE_TIMEOUT_SECONDS` | `25` / `5` | Requests handled at once (keep at or below the pool size; `0` turns the limit off) and the seconds an extra request waits before getting a 503 |
| `LOG_LEVEL` | `INFO` | `DEBUG`, `INFO`, `WARNING` or `ERROR` |
| `LOG_FORMAT` | `json` | `json` for servers and log tools, `text` for reading logs in a terminal |
| `METRICS_ENABLED` | `true` | Serve `/metrics`. When `false`, the endpoint does not exist |
| `METRICS_TOKEN` | none | Bearer token required by `/metrics` when set. At least 32 characters. Required in staging and production while metrics are enabled, and must differ from the JWT and OTP secrets |
| `INCIDENT_PHOTO_STORAGE_DIR` | `storage/incident_photos` | Where photos are written |
| `INCIDENT_PHOTO_MIN_COUNT` / `_MAX_COUNT` | `3` / `10` | Photos required to report an incident |
| `INCIDENT_PHOTO_MAX_SIZE_BYTES` | `10 MiB` | Per-photo size limit |
| `INCIDENT_PHOTO_MAX_TOTAL_BYTES` | `60 MiB` | Combined size limit per upload |
| `INCIDENT_PHOTO_MAX_PIXELS` | `40,000,000` | Decoded pixel limit per photo |
| `INCIDENT_PHOTO_MAX_DISTANCE_METERS` | `100` | Maximum distance between a photo's capture position and the incident. The production deployment sets `500` so people can photograph hazards such as fires from a safe distance. The frontend reads its own `VITE_MAX_PHOTO_DISTANCE_M` and should match |
| `INCIDENT_PHOTO_ALLOW_EXIF_UPLOAD` | `false` | When `false`, photos must come from the in-app camera with capture details. Turn on only to accept gallery photos with embedded GPS |
| `INCIDENT_PHOTO_MAX_GPS_ACCURACY_METERS` | `50` | Worst GPS accuracy accepted for a capture |
| `INCIDENT_PHOTO_MAX_CAPTURE_AGE_MINUTES` | `60` | How old a capture may be when uploaded |
| `INCIDENT_PHOTO_CAPTURE_CLOCK_SKEW_MINUTES` | `5` | How far ahead of the server clock a capture time may be |
| `VOICE_NOTE_STORAGE_DIR` | `storage/voice_notes` | Where voice messages are written |
| `VOICE_NOTE_MAX_SIZE_BYTES` | `5 MiB` | Size limit per voice message |

The app validates its settings at startup and refuses to start if:

- either secret is shorter than 32 characters, or the two secrets are identical;
- `JWT_SESSION_ABSOLUTE_EXPIRE_DAYS` is shorter than `JWT_REFRESH_TOKEN_EXPIRE_DAYS`;
- `OTP_PROVIDER` is `fast2sms` and `FAST2SMS_API_KEY` is missing;
- `APP_ENV` is `staging` or `production` while `OTP_PROVIDER` is `console` or `RATE_LIMIT_STORAGE_URI` is `memory://` (so production needs Redis and a real SMS provider);
- `APP_ENV` is `staging` or `production` while metrics are enabled and `METRICS_TOKEN` is missing or equal to the JWT or OTP secret.

## Project structure

```
app/
  api/routes/     HTTP endpoints: auth, staff_auth, token, me, incidents,
                  incident_photos, incident_voice, incident_updates, admin,
                  official_alerts, advisories, road_advisory, health, metrics
  core/           settings, security, roles, rate limiting, logging,
                  request middleware, metrics definitions
  db/             engine, sessions, query and connection-pool instrumentation
  models/         SQLAlchemy models
  schemas/        request and response models
  services/       business logic: OTP, refresh tokens, incidents, photos,
                  photo capture checks, voice messages, NDMA advisories,
                  road advisory
  providers/otp/  OTP delivery providers (console and Fast2SMS)
alembic/          database migrations
scripts/          operational scripts, a traffic generator, load-test seeding
                  and a slow-query digest
loadtests/        Locust scenarios, the stepped stress shape and the recorded
                  baseline (round0-baseline.md)
tests/            automated tests (run against a real PostgreSQL database)
monitoring/       Prometheus config, alert rules and tests, Grafana dashboard
.github/          CI workflow and Dependabot configuration
Dockerfile        API image (multi-stage build, runs as a non-root user)
docker-compose.yml  PostgreSQL, the API (profile `app`), monitoring (profile `monitoring`)
docker-compose.prod.yml  Production stack: Caddy, Redis, one-shot migrations, the API
Caddyfile         HTTPS reverse proxy configuration for production
```

## What is implemented

**Authentication**

- Citizen login with phone number and OTP. Codes are stored only as HMAC verifiers. Requests are throttled per phone number, and a new code invalidates earlier ones.
- OTP codes can be sent by SMS through Fast2SMS (Indian +91 numbers). The console provider is allowed only when `APP_ENV` is `development`.
- Staff login (`SUPER_ADMIN`, `ADMIN`, `OFFICIAL`) with phone and password. Login performs one password verification even for unknown numbers, so response time does not reveal which accounts exist. Outdated password hashes are upgraded automatically.
- New staff accounts have a temporary password and cannot use any endpoint except password change until they set their own.

**Tokens and sessions**

- Short-lived access tokens carry a `token_version`. A password change or deactivation invalidates them immediately.
- Refresh tokens are hashed at rest, rotate on every use, belong to a session family with an absolute lifetime, and reuse of a rotated token revokes the whole family. A credential change or deactivation revokes every session the user holds.

**Accounts**

- A `SUPER_ADMIN` creates admins. Admins and super admins create officials, each with an assigned district and tehsil validated against the official J&K list in `app/core/incident_options.py`.
- Admins and super admins can list staff accounts, deactivate or reactivate them, and set a temporary password. Deactivation ends all of the account's sessions.

**Incidents**

- A report is created as a `DRAFT` and becomes `REPORTED` only when 3 to 10 valid photos are uploaded.
- Photos are taken with the in-app camera. At the moment of capture the phone sends its latitude, longitude, GPS accuracy and time. The server refuses a photo whose position is too far from the incident, whose GPS is too vague, or whose time is too old or in the future, and refuses the same photo added twice. The values are stored with each photo so officials can see how it was taken. Photos are also validated by real image content (JPEG, PNG, WEBP), size and pixel count, and stored copies are re-encoded **without EXIF or GPS metadata**.
- A reporter can attach one voice message (up to 5 MiB) to an incident, so people who cannot type can still describe what is happening. Officials and admins can listen to it with the same access rules as the incident.
- Report creation is safe to retry. A client sends an `Idempotency-Key`; if the response is lost and the client retries, the server returns the original incident instead of creating a second one.
- Input is validated: known categories, districts and tehsils, bounded counts, a size limit on free-form departmental details, and no future incident times.
- Access is role-aware: citizens see their own incidents, officials see submitted incidents in their jurisdiction, and admins see everything through a filterable, paginated list.
- Staff move a submitted incident through its statuses and keep internal notes. Every change records who made it.

**Official information for the public**

- **NDMA SACHET alerts.** The backend reads the NDMA SACHET feed politely (at most once every ten minutes, with a timeout and a size limit), keeps only alerts that mention a J&K district, stores them and shows the text as issued with a link to the source. Served at `/api/v1/public/advisories`; no login needed.
- **Road advisory.** The J&K Traffic Police advisory PDF is fetched and parsed with `pypdf` into a table of road statuses and the traffic control unit contacts. The text is extracted, not generated or summarised by AI, and the page links to the original. Refreshes are more frequent in the afternoon window when the daily advisory is usually published. Served at `/api/v1/public/road-advisory`; no login needed.
- **Official alerts for officials.** `GET /api/v1/incidents/assigned/summary` tells a field official how many reports in their district and tehsil still wait for acknowledgement, and the id of the newest one, so the app can show a badge and play a sound when a new report arrives.

**Web frontend (separate repository)**

- React, TypeScript and Vite. In development it forwards `/api` to the backend, so the browser sees one origin and no CORS setup is needed.
- A report is saved on the phone (IndexedDB) before it is sent, and sent again automatically when the connection returns. The same `Idempotency-Key` is reused on retries, so a dropped connection never creates a duplicate.
- Voice messages can be recorded in the browser, and the description can be dictated with the browser's speech recognition (English, Hindi or Urdu where the browser supports it).
- Photos come from an in-app camera screen that shows live GPS accuracy and the distance to the incident, and prints the coordinates and time onto each photo.

**Platform**

- Alembic migrations, a startup configuration check, validation errors that never echo submitted values, a script to purge abandoned drafts, and a CI pipeline.
- Structured logs with request IDs, liveness and readiness endpoints, Prometheus metrics, a Grafana dashboard and alert rules (see [Observability](#observability)).

## API endpoints

All paths are under `/api/v1` unless shown. "Any user" means any authenticated account that has no pending password change.

| Method | Path | Access | Purpose |
|---|---|---|---|
| GET | `/` (no prefix) | Public | Returns a "running" message. Use the health endpoints for checks |
| GET | `/health/live` (no prefix) | Public | Liveness: the process is running. Never touches the database |
| GET | `/health/ready` (no prefix) | Public | Readiness: runs `SELECT 1`. Returns `503` with a generic body if the database is unavailable |
| GET | `/metrics` (no prefix) | Bearer `METRICS_TOKEN` when set | Prometheus metrics. Hidden from `/docs` |
| POST | `/auth/citizen/request-otp` | Public | Request an OTP. The response is identical whether or not one was sent |
| POST | `/auth/citizen/verify-otp` | Public | Exchange a valid OTP for tokens, creating the citizen account if needed |
| POST | `/auth/staff/login` | Public | Staff phone and password login |
| POST | `/auth/staff/change-password` | Staff | Change password. Required for new accounts |
| POST | `/auth/refresh` | Public (refresh token) | Rotate a refresh token and get a new access token |
| POST | `/auth/logout` | Public (refresh token) | Revoke a session. Always succeeds |
| GET | `/me` | Any user | The caller's profile, including an official's assigned district and tehsil |
| GET | `/public/advisories` | Public | Recent NDMA SACHET alerts that mention a J&K district. 60 per minute per IP |
| GET | `/public/road-advisory` | Public | The latest road advisory table and traffic control unit contacts, with a link to the source. 60 per minute per IP |
| GET | `/incidents/options` | Public | Categories, severity levels, damage situations, districts |
| GET | `/incidents/options/tehsils` | Public | Tehsils for a district |
| POST | `/incidents` | Any user | Create a `DRAFT` incident. Officials may only report inside their jurisdiction. Optional `Idempotency-Key` header (8 to 64 characters: letters, digits, `_`, `-`): a retry with the same key returns the original incident with `200`; the same key with different data returns `409` |
| POST | `/incidents/{id}/photos` | Reporter | Upload 3 to 10 camera photos with a `captures` form field (a JSON list with one entry per photo: `latitude`, `longitude`, `accuracy_m`, `captured_at`), and submit the incident |
| GET | `/incidents/{id}/photos` | Role-dependent | List an incident's photos with how each was captured. Same access as the incident |
| GET | `/incidents/{id}/photos/{photo_id}/image` | Role-dependent | The photo itself. Same access as the incident; sent with `Cache-Control: private` |
| POST | `/incidents/{id}/voice` | Reporter | Attach one voice message (WebM, MP4/M4A or Ogg, up to 5 MiB) |
| GET | `/incidents/{id}/voice` | Role-dependent | List an incident's voice messages. Same access as the incident |
| GET | `/incidents/{id}/voice/{note_id}/audio` | Role-dependent | The audio itself. Same access as the incident |
| GET | `/incidents/my` | Any user | The caller's own incidents (paginated) |
| GET | `/incidents/assigned` | Official | Submitted incidents in the official's district and tehsil |
| GET | `/incidents/assigned/summary` | Official | Count of reports waiting for acknowledgement and the newest id (drives the badge and sound) |
| GET | `/incidents/{id}` | Role-dependent | Citizens: own. Officials: own jurisdiction. Admins: all |
| POST | `/incidents/{id}/status` | Official, Admin, Super admin | Move a submitted incident to its next status, with an optional note |
| POST | `/incidents/{id}/notes` | Official, Admin, Super admin | Add an internal note |
| GET | `/incidents/{id}/updates` | Official, Admin, Super admin | The staff timeline of notes and status changes. Citizens never see it |
| GET | `/admin/check-access` | Admin, Super admin | Confirms admin access |
| POST | `/admin/admins` | Super admin | Create an admin |
| POST | `/admin/officials` | Admin, Super admin | Create an official |
| GET | `/admin/incidents` | Admin, Super admin | Filter by district, tehsil, category, status and date; paginated |
| GET | `/admin/accounts` | Admin, Super admin | List staff accounts (admins see officials, super admins see all staff); filter by role, active state or text |
| PATCH | `/admin/accounts/{id}/active` | Admin, Super admin | Deactivate or reactivate an account. Deactivating ends all of its sessions |
| POST | `/admin/accounts/{id}/reset-password` | Admin, Super admin | Set a temporary password; the person must change it at next sign-in |

The authoritative reference is the generated schema at `/docs`, `/redoc` and `/openapi.json`.

## Roles and permissions

| Role | Can do |
|---|---|
| `CITIZEN` | Log in with OTP, report incidents, view own incidents |
| `OFFICIAL` | Staff login, report inside their jurisdiction, view submitted incidents in their jurisdiction |
| `ADMIN` | Everything an official can, create officials, list and filter all incidents, work any incident, deactivate or reset officials |
| `SUPER_ADMIN` | Everything an admin can, create admins, deactivate or reset admins |

Nobody can deactivate or reset their own account, a peer, or someone above them. A super admin cannot be managed through the API.

Roles are defined once in `app/core/roles.py`. An unknown role name passed to `require_roles` fails at startup instead of silently denying access.

## Incident lifecycle

```
POST /incidents          POST /incidents/{id}/photos
   (create)       -->        (3-10 camera photos)
                  DRAFT  -------------------------->  REPORTED
```

- A `DRAFT` is visible to its author and to admins. Other officials and citizens cannot see it.
- Photo upload and the status change happen in one database transaction. If any photo is rejected, no files are kept and the incident stays a draft.
- A report saved while offline reaches the server as a `DRAFT`. The reporter then adds photos from the camera while online.
- Drafts that are never completed can be removed with `python -m scripts.purge_stale_drafts`.

After the photos arrive, staff work the incident through four more statuses. Each change is recorded with who made it and an optional note.

```
REPORTED --> ACKNOWLEDGED --> IN_PROGRESS --> RESOLVED
                  |                ^             |
                  +--> RESOLVED    +-------------+   (reopen)
```

- Officials can change status only for incidents in their own district and tehsil. Admins can change any.
- An invalid jump (for example `REPORTED` straight to `RESOLVED`) is refused with 409, and nothing is recorded.
- The status change locks the incident row, so two people acting at the same moment cannot both move it from the same status.
- Notes are internal. Citizens see only the current status, never notes or the timeline.

## Rate limiting

| Endpoint | Limit (per IP) |
|---|---:|
| `POST /auth/citizen/request-otp` | 3 per minute |
| `POST /auth/citizen/verify-otp` | 10 per minute |
| `POST /auth/staff/login` | 5 per minute |
| `POST /auth/staff/change-password` | 5 per minute |
| `POST /auth/refresh` | 30 per minute |
| `POST /auth/logout` | 30 per minute |

The public advisory endpoints are limited to 60 per minute per IP. Violations return `429`. OTP sends are also limited **per phone number** in the OTP service, and a throttled request receives the same response as a successful one.

Per-IP counters are kept in Redis in production (`RATE_LIMIT_STORAGE_URI=redis://...`), so they are shared and survive an API restart.

Behind a reverse proxy, start Uvicorn with `--proxy-headers --forwarded-allow-ips=<proxy IP>` so the real client IP is used. Never trust forwarded headers from arbitrary clients. In the AWS deployment the browser talks to Vercel, which forwards `/api` to Caddy, which forwards to the API. Caddy is configured to trust the forwarded headers of that chain and the API container sets `FORWARDED_ALLOW_IPS="*"`, which is acceptable only because the API port is bound to `127.0.0.1` and reachable solely through Caddy.

## Database and migrations

PostgreSQL is accessed through SQLAlchemy; the schema is managed only by Alembic.

```powershell
alembic upgrade head                           # apply migrations
alembic revision --autogenerate -m "describe"  # create a migration from model changes
alembic check                                  # fail if models and migrations disagree
```

Review every autogenerated migration before committing it. After pulling a migration, run `alembic upgrade head` against **both** your development and test databases. Tests do not create tables themselves, so a test database that was not migrated fails with "relation does not exist".

Tables: `users`, `otp_challenges`, `refresh_tokens`, `incidents`, `incident_photos`, `incident_updates`, `incident_voice_notes`, `advisories`, `road_advisories`.

Recent migrations:

- `a1d4e8c27b53`: staff timeline of notes and status changes (`incident_updates`).
- `b7c3d9f1a246`: voice messages table (`incident_voice_notes`).
- `c4e8a1b9d2f7`: idempotency key and request hash on `incidents`, unique per reporter.
- `d8f2b6a3c914`: capture details on `incident_photos` (`source`, capture latitude, longitude, accuracy and time).
- `e5a7c3d91b28`: NDMA SACHET alerts (`advisories`).
- `f1b8d4e62a97`: road advisories (`road_advisories`).

Indexes on `incidents`: the primary key, `reporter_id`, `(status, created_at)`, `(created_at DESC, id DESC)` for the unfiltered admin list, and `(lower(district), lower(tehsil), created_at DESC, id DESC)` for officials' lists. The district, tehsil and category filters compare `lower(column)`, so an index on the plain column would not be used; they need expression indexes like the last one. Migration `f3a9c2d4b6e1` builds the two newest indexes with `CREATE INDEX CONCURRENTLY`, so inserts are not blocked while it runs.

Connections come from a pool (`DB_POOL_SIZE` plus `DB_MAX_OVERFLOW`). Opening a connection gives up after 5 seconds, so a database outage fails requests quickly instead of hanging. Waiting for a free connection from a full pool uses SQLAlchemy's default timeout of 30 seconds.

To stop requests waiting for each other's connections, the app handles at most `MAX_CONCURRENT_REQUESTS` requests at once (default 25, below the pool capacity of 30). Extra requests wait in a queue that uses no thread or connection, and get a 503 with `Retry-After` after `REQUEST_QUEUE_TIMEOUT_SECONDS`. Health checks and `/metrics` are never limited. Settings that put the limit above the pool capacity are rejected at startup.

## Observability

Logs say what happened to one request, metrics say how the system is doing overall, and alerts say when to look.

### Logs and request IDs

- Every request writes one access-log line. In JSON mode the fields are `time`, `level`, `logger`, `message`, `request_id`, `method`, `route`, `status`, `duration_ms` and `client_ip` (plus `exception` for errors).
- `route` is the **route template** (`/api/v1/incidents/{incident_id}`), never the real URL, so IDs and query strings stay out of the logs. Unknown paths are logged as `unmatched`.
- Every response carries an `X-Request-ID` header, and the same ID appears on every log line written while handling that request. A caller may supply its own ID only if it is 8 to 64 characters of letters, digits and dashes; anything else is replaced, which prevents forged log lines.
- Only an allow-list of fields is ever written to the access log. Request bodies, passwords, tokens and OTPs are never logged.
- Unhandled errors are logged once with a stack trace and the request ID, and the client receives a generic `500` response.
- Health checks and `/metrics` requests are logged at `DEBUG` only, to keep normal logs readable.

### Health checks

- `GET /health/live` answers whether the process is running. It never touches the database, so a database outage does not make the platform restart a healthy app.
- `GET /health/ready` runs `SELECT 1` and returns `503` with `{"status": "unavailable"}` if the database does not answer. The failure reason is logged but never returned.

### Metrics

`GET /metrics` serves Prometheus metrics. When `METRICS_TOKEN` is set, the request must carry `Authorization: Bearer <token>`; the token is compared in constant time.

| Metric | Type | Labels | Meaning |
|---|---|---|---|
| `http_requests_total` | counter | `method`, `route`, `status` | Requests handled |
| `http_request_duration_seconds` | histogram | `method`, `route` | Time to handle a request |
| `http_requests_in_progress` | gauge | none | Requests being handled right now |
| `http_requests_waiting` | gauge | none | Requests queued by the concurrency limit |
| `http_requests_shed_total` | counter | none | Requests rejected with 503 after waiting too long |
| `db_pool_capacity` | gauge | none | Pool size plus overflow |
| `db_pool_connections_in_use` | gauge | none | Connections checked out right now |
| `db_pool_connections_idle` | gauge | none | Open connections waiting in the pool |
| `db_connections_opened_total` | counter | none | New database connections opened |
| `db_query_duration_seconds` | histogram | `operation` | Time per statement (`SELECT`, `INSERT`, `UPDATE`, `DELETE`, `OTHER`) |
| `threadpool_threads_total` | gauge | none | Worker threads available to plain `def` routes |
| `threadpool_threads_in_use` | gauge | none | Worker threads busy right now |
| `threadpool_requests_waiting` | gauge | none | Requests waiting for a free worker thread |

Label values are deliberately bounded: routes are templates, unusual HTTP methods become `OTHER`, and SQL text is reduced to five operation names. Unbounded labels (raw URLs, user IDs, phone numbers) would make the number of stored time series grow without limit. `/metrics` does not count itself.

Metrics live in the memory of one process. With several Uvicorn workers each would report its own numbers; see [Known limitations](#known-limitations).

### Monitoring stack (local)

Prometheus and Grafana run in Docker Compose behind a `monitoring` profile, so a plain `docker compose up -d` still starts only PostgreSQL.

1. Create `monitoring/metrics_token` containing only the metrics token, on one line. The file is Git-ignored (`monitoring/metrics_token*`). Create it **before** starting the stack, otherwise Docker creates a folder with that name.
2. `monitoring/prometheus.yml` was written for the earlier Render demo. To watch an app running on your own computer, comment out the `resqgrid-render` job and uncomment `resqgrid-local`. The production deployment runs with `METRICS_ENABLED=false`, so it is not scraped.
3. Start the stack:

```powershell
docker compose --profile monitoring up -d
```

| Service | Address | Notes |
|---|---|---|
| Prometheus | `http://localhost:9090` | `/targets` shows whether scraping works, `/alerts` shows alert state |
| Grafana | `http://localhost:3000` | Login `admin` with the password from `GRAFANA_ADMIN_PASSWORD` (default `admin`; local only, bound to 127.0.0.1) |

Prometheus pulls from the app every 15 seconds, so it can watch a deployed app from any machine that can reach its URL. Data is only collected while the stack is running.

Generate traffic for the graphs with:

```powershell
python -m scripts.demo_traffic --url http://127.0.0.1:8000 --seconds 60 --rps 20
```

Keep the rate low when pointing it at a deployed free-tier service.

### Dashboard

Grafana loads `monitoring/grafana/dashboards/resqgrid-overview.json` automatically. It has 15 panels in two groups:

- **Service health (RED):** requests per second, server error rate, p95 latency, requests in progress, traffic by route, responses by status code, latency percentiles, average latency by route, slowest routes.
- **Resources (why latency changes):** database connections in use against capacity, new connections per minute, query time and query rate by operation, the share of request time spent in the database, and worker threads busy against total and waiting.

### Alerts

Rules live in `monitoring/alerts.yml` and are evaluated by Prometheus every 15 seconds.

| Alert | Fires when | Severity |
|---|---|---|
| `AppDown` | Prometheus cannot scrape the app for 2 minutes | critical |
| `HighServerErrorRate` | More than 5% of API requests return 5xx for 5 minutes (needs at least 20 requests in 5 minutes) | critical |
| `RepeatedServerErrors` | At least 5 API requests return 5xx within 10 minutes. Covers quiet periods where a percentage is meaningless | warning |
| `HighLatency` | The slowest 5% of API requests exceed 2 seconds for 10 minutes. Photo uploads are excluded | warning |

The rules have unit tests in `monitoring/alerts_test.yml`. They feed fake metric series to the rules and check that each alert fires when it should and stays quiet when it should not:

```powershell
docker run --rm -v "${PWD}/monitoring:/m:ro" --entrypoint promtool prom/prometheus:v3.5.0 test rules /m/alerts_test.yml
```

Alertmanager is not configured, so alerts appear on the Prometheus page but do not reach a phone or inbox yet. The thresholds are provisional until a load test shows real behavior.

## Testing and CI

Tests run against a dedicated PostgreSQL database named `resqgrid_test`. A safety check in `tests/conftest.py` refuses any other database name and refuses the application database. This keeps tests from writing fake data into real records. Each test runs inside a transaction that is rolled back, and rate-limit counters are reset before every test.

```powershell
# One-time: create and migrate the test database
docker exec resqgrid-postgres psql -U resqgrid -d resqgrid -c "CREATE DATABASE resqgrid_test;"
$env:DATABASE_URL = "postgresql+psycopg://USER:PASSWORD@localhost:5432/resqgrid_test"
alembic upgrade head
Remove-Item Env:DATABASE_URL
```

Put `TEST_DATABASE_URL` in `.env` (`pytest-dotenv` loads it), then:

```powershell
python -m pytest -q            # run everything
ruff check .                   # lint
ruff format .                  # format
```

About 470 tests pass. The test suite covers authentication, access control, incident visibility, the status workflow, account management, photo upload hardening, camera capture checks, voice messages, idempotent report creation, the Fast2SMS provider, the SACHET feed reader and the road advisory parser.

GitHub Actions (`.github/workflows/ci.yml`) runs lint, a formatting check, and the full test suite with a coverage report against a PostgreSQL service container on every push to `main` and every pull request. Dependencies are installed from `uv.lock` with `--frozen`, so a stale lock file fails the build. Dependabot proposes updates to GitHub Actions and Python packages weekly; CI tests each one before you merge it.

`main` is protected by a ruleset that requires a pull request and passing `lint` and `test` checks. The alert-rule tests (`promtool`) are run by hand and are not part of CI yet.

## Load testing

Load tests live in `loadtests/`. They run against the API in Docker with fixed limits (1 CPU, 512 MB, one Uvicorn worker), so results can be compared from one change to the next.

```powershell
docker compose --profile app up -d --build           # PostgreSQL, migrations, API
python -m scripts.seed_load_test_data --confirm      # about 10,000 users and 200,000 incidents
```

The seed script refuses to run against a database that is not local. Locust creates access tokens directly, because login is rate limited and a load generator sends everything from one address, so set a long token lifetime in the shell that runs it. The stepped run adds 50 users every 60 seconds, up to 800:

```powershell
$env:JWT_ACCESS_TOKEN_EXPIRE_MINUTES = "240"
$env:LOAD_TEST_THINK_MIN = "0.5"
$env:LOAD_TEST_THINK_MAX = "1.5"
$env:STEP_USERS = "50"; $env:STEP_SECONDS = "60"; $env:MAX_USERS = "800"
locust -f loadtests/locustfile.py,loadtests/stress_shape.py --host http://127.0.0.1:8000 --headless --csv loadtests/results/round0/step1 --only-summary
python -m loadtests.summarize_steps loadtests/results/round0/step1
```

To find slow queries, have PostgreSQL log statements slower than 20 ms, run a load test, then summarise the log:

```powershell
docker compose exec -T postgres psql -U resqgrid -d resqgrid -c "ALTER SYSTEM SET log_min_duration_statement = 20;"
docker compose exec -T postgres psql -U resqgrid -d resqgrid -c "SELECT pg_reload_conf();"
docker logs resqgrid-postgres --since 15m 2>&1 | python -m scripts.slow_query_digest
```

Switch the logging off afterwards with `ALTER SYSTEM RESET log_min_duration_statement;` and another reload, because it adds overhead and changes what you measure.

Change one thing per round, repeat the same stepped run, and record the result in the rounds log at the end of `loadtests/round0-baseline.md`. Raw CSV results are not committed (`loadtests/results/` is ignored).

## Scripts

| Command | Purpose |
|---|---|
| `python -m scripts.bootstrap_super_admin` | Create the first `SUPER_ADMIN`. Prompts for the phone and password; nothing is stored in code or logs |
| `python -m scripts.purge_stale_drafts --days 7` | Delete `DRAFT` incidents older than the given number of days. Suitable for a daily scheduled job |
| `python -m scripts.demo_traffic --seconds 60 --rps 20` | Send a mix of requests to a running app so the dashboard has data. Options: `--url`, `--seconds`, `--rps` |
| `python -m scripts.seed_load_test_data --confirm` | Fill a **local** database with fake users and incidents for load tests. Options: `--citizens`, `--officials`, `--admins`, `--incidents`, `--seed`, `--reset` |
| `docker logs resqgrid-postgres --since 15m 2>&1 \| python -m scripts.slow_query_digest` | Summarise PostgreSQL slow-query log lines, grouped by statement. Needs `log_min_duration_statement` set (see [Load testing](#load-testing)) |

## Production deployment (AWS)

The live system is deployed like this:

```
Browser
  -> Vercel (static React build; vercel.json rewrites /api/* to the API domain)
  -> Caddy (HTTPS certificate from Let's Encrypt, request body limit 70 MB)
  -> FastAPI container (Uvicorn, one container, bound to 127.0.0.1:8000)
  -> RDS PostgreSQL 16 (private, not publicly accessible)

Redis 7 container (rate-limit counters only, no persistence)
EBS volume (Docker volume) for photos and voice messages
```

Everything except the frontend and the database runs on one EC2 instance (Ubuntu, Docker and Docker Compose, 2 GiB RAM plus swap) in the Mumbai region (`ap-south-1`) with an Elastic IP. The API is served on a free DuckDNS subdomain, `https://resqgrid.duckdns.org`; health check: `https://resqgrid.duckdns.org/health/ready`.

| Part | Choice |
|---|---|
| Database | RDS PostgreSQL 16 on `db.t4g.micro`, 20 GiB, private subnet access only, 7-day automated backups |
| Compute | One EC2 instance running `docker-compose.prod.yml` |
| HTTPS | Caddy with automatic certificates; `trusted_proxies` set so the visitor IP forwarded by Vercel is used for rate limits |
| Rate limits | Redis container (`RATE_LIMIT_STORAGE_URI=redis://redis:6379/0`) |
| OTP | Fast2SMS (`OTP_PROVIDER=fast2sms`), Indian +91 numbers |
| Files | Photos and voice messages on an EBS-backed Docker volume mounted at `/app/storage` |
| Secrets | A `.env` file on the server only (not in git, mode 600) |

`docker-compose.prod.yml` defines four services: `caddy`, `redis`, `migrate` (runs `alembic upgrade head` once and exits) and `api` (starts only after migrations finish and Redis is healthy; limited to 1 CPU and 768 MB).

Server `.env` (never commit; generate secrets with `openssl rand -hex 32`):

| Variable | Value in production |
|---|---|
| `APP_ENV` | `production` |
| `DATABASE_URL` | `postgresql+psycopg://USER:PASSWORD@<rds-endpoint>:5432/resqgrid?sslmode=require` |
| `RATE_LIMIT_STORAGE_URI` | `redis://redis:6379/0` |
| `OTP_PROVIDER`, `FAST2SMS_API_KEY` | `fast2sms` and the provider key |
| `JWT_SECRET_KEY`, `OTP_HMAC_SECRET` | Two different random values, 32+ characters |
| `METRICS_ENABLED` | `false` (or enabled with a `METRICS_TOKEN`) |
| `INCIDENT_PHOTO_MAX_DISTANCE_METERS` | `500` |
| `LOG_FORMAT` | `json` |

Deploy or update:

```bash
git pull
docker compose -f docker-compose.prod.yml up -d --build
docker compose -f docker-compose.prod.yml logs -f api
```

Create the first super admin once, on the server:

```bash
docker compose -f docker-compose.prod.yml run --rm -e PYTHONPATH=/app api python scripts/bootstrap_super_admin.py
```

Frontend side: the Vercel project keeps `vercel.json` with a rewrite of `/api/:path*` to `https://resqgrid.duckdns.org/api/:path*` and sets `VITE_MAX_PHOTO_DISTANCE_M=500` to match the backend. The browser therefore sees one origin and no CORS setup is needed.

## Deployment notes

- Use `/health/live` for platform liveness checks and `/health/ready` for readiness. A check that depends on the database would make a platform restart a healthy app during a database outage, which does not fix the database.
- The earlier demo on Render's free tier (console OTP, in-memory rate limits, disk lost on restart) has been replaced by the AWS deployment above. The repository still works on Render-style hosts with a Python build, but that is no longer the supported path.
- Startup validation refuses a production configuration that would be unsafe (console OTP, in-memory rate limits, missing metrics token while metrics are on).

## Development workflow

- Work on a branch, open a pull request into `main`, and merge only when CI is green.
- Run `ruff check .`, `ruff format .` and `python -m pytest -q` before pushing.
- Add or change dependencies with `uv add <package>`, and commit both `pyproject.toml` and `uv.lock`.
- Upgrade one package with `uv lock --upgrade-package <name>`, or all of them with `uv lock --upgrade`, then run the tests.
- Every behavior change comes with tests. For security-relevant code, check that the new test fails when the fix is removed.
- Never commit secrets. `.env` and `monitoring/metrics_token*` are ignored; check with `git check-ignore -v <file>` before creating a secret file.
- Update this README in the same pull request as the feature (see [Maintaining this README](#maintaining-this-readme)).

## Security design

- Phone numbers are validated in international format; OTPs are six random digits, hashed with an HMAC bound to the challenge and phone, expire after 5 minutes, and are single use.
- The JWT algorithm is fixed by the server, never read from the token, and issuer, audience and required claims are enforced.
- The caller's role is read from the database on every request, so role changes and deactivation take effect immediately.
- Passwords are Argon2id hashes with a 12-character minimum. Public login errors are identical for unknown users and wrong passwords.
- Ownership and jurisdiction are checked on the server for every incident, photo and voice message operation.
- Uploads are validated by decoding the image or recognising the audio container, never by filename or client content type, and photos are re-encoded without metadata before storage.
- Photo capture details come from the phone, so they are checked against the incident (distance, accuracy, age) and stored with the photo. A determined person with a fake-location tool can still fake them; see [Known limitations](#known-limitations).
- Idempotency keys are scoped to the reporter, and a key reused with different data is refused.
- The database port in `docker-compose.yml` is bound to `127.0.0.1`, and so are the Prometheus and Grafana ports.
- Logs record route templates, never raw URLs, query strings, request bodies, passwords, tokens or OTPs. Caller-supplied request IDs are validated before use.
- Unhandled errors and failed readiness checks return generic responses; details go only to the log.
- `/metrics` requires a bearer token outside development, compared in constant time. The token is read from a Git-ignored file by Prometheus and never appears in configuration committed to the repository.
- Secrets live in environment variables and are never committed. CI uses throwaway values that exist only inside the workflow.

## Known limitations

- **Photo location is client-supplied.** The in-app camera stamps and records the phone's GPS reading, and the server checks it, but a fake-location app or a direct API call can still forge it. Strong protection needs a native app with device attestation (for example Play Integrity).
- **Photos and voice messages are stored on one server's disk.** They sit on an EBS volume on the single EC2 instance, so they survive restarts but there is only one copy and only one instance can serve them. Object storage (S3) is the planned fix.
- **Reports saved offline do not include photos.** Photos are added after the report reaches the server, so an offline report stays a draft until then.
- **Speech-to-text uses the browser.** In Chrome the dictated audio is processed by Google's speech service, and it is not available in every browser.
- **No audit log yet.** Admin access to reporter phone numbers is not recorded.
- **A lost refresh response looks like token reuse.** If the server rotates a token but the client never receives the reply, the retry revokes the session family and the user must sign in again.
- **Naive timestamps** (no timezone) in `incident_datetime` are accepted but cannot be checked against the clock.
- **No request body size limit in the app.** Caddy limits request bodies to 70 MB in the deployment; any other proxy must set its own limit.
- **No security headers or CORS configuration yet.** The web frontend avoids CORS in development by forwarding `/api`, but an app served from another origin will need it.
- **Single-instance deployment.** One EC2 instance runs the API, Redis and Caddy, so there is no failover; there is no staging environment. The database has automated RDS backups, but the photo volume does not have its own backup schedule.
- **Official feeds depend on external websites.** The NDMA SACHET feed and the Traffic Police PDF are read from their public pages; if their format changes the parsers need updating, and the API shows the last stored data meanwhile.
- **Metrics are per process.** With several Uvicorn workers each would report its own numbers. Prometheus multiprocess mode would be needed.
- **Alerts are only a first version.** There is no Alertmanager, so nothing is delivered to a phone or inbox, and rules are evaluated only while Prometheus is running (currently on a developer machine). The first 5xx on a brand-new route/status series is not counted by the rate-based alerts, because Prometheus cannot see a counter go from 0 to 1 on a series it has just created.
- **No log search.** Logs are structured but only viewed through the hosting platform or a terminal.
- **Capacity is limited and only partly measured.** In the Round 0 load test (API container limited to 1 CPU and 512 MB, 10,209 users and 200,003 incidents) the API stayed healthy up to 150 simulated users and collapsed at 200, when the database connection pool ran dry (`QueuePool limit of size 10 overflow 20 reached`). The Round 1 list indexes moved the collapse to 300 users, but it was still a sudden collapse, not a gradual slowdown. Details are in `loadtests/round0-baseline.md`. The alert thresholds are still provisional.

## Roadmap

1. Load testing and capacity planning (in progress): the seeding script, Locust scenarios, a resource-limited container, a Round 0 baseline and list indexes are done. Round 2 adds a limit on concurrent requests (see [Database and migrations](#database-and-migrations)). Next: re-measure the collapse, then workers and caching, one change per round.
2. Append-only audit log for logins, account changes, status changes and admin data access.
3. Object storage for photos and voice messages with authorized, short-lived download links.
4. A staging environment, backup of the photo volume and written runbooks. (Redis-backed rate limiting, Fast2SMS and the AWS production deployment are done.)
5. Security headers and CORS.
6. Android app that wraps the web frontend (CORS, an absolute API address, secure token storage).
7. An urgent report path for incidents without photos, marked as unverified.
8. DSS integration using a transactional outbox with retries and signed payloads.
9. Alertmanager with a notification channel, log search (Loki or an ELK stack) and error tracking (Sentry).

## Change log

Newest first. Add a line for every merged feature or fix.

| Date | Change |
|---|---|
| 2026-12 | AWS production deployment: EC2 with Docker Compose, RDS PostgreSQL, Redis rate limits, Caddy HTTPS; frontend on Vercel (`docker-compose.prod.yml`, `Caddyfile`) |
| 2026-12 | J&K Traffic Police road advisory and traffic control unit contacts (migration `f1b8d4e62a97`) |
| 2026-12 | NDMA SACHET alerts for J&K districts (migration `e5a7c3d91b28`) and the official alerts summary for officials |
| 2026-12 | Camera-verified photos: capture position, accuracy and time sent with each photo and checked by the server; gallery uploads off by default (migration `d8f2b6a3c914`) |
| 2026-12 | Retry-safe report creation with an `Idempotency-Key` header (migration `c4e8a1b9d2f7`) |
| 2026-12 | Voice messages on incidents: upload, list and playback (migration `b7c3d9f1a246`) |
| 2026-12 | Fast2SMS OTP provider for Indian numbers |
| 2026-11 | Staff workflow: photo list and image endpoints, incident status changes with notes and history (migration `a1d4e8c27b53`), account management (list, deactivate, reset password), and the assigned district and tehsil in `/me` and the staff login response |
| 2026-11 | Round 2 of load testing: a limit on concurrent requests (`MAX_CONCURRENT_REQUESTS`) with a wait queue and a 503 when overloaded, plus the `http_requests_waiting` and `http_requests_shed_total` metrics |
| 2026-11 | Round 1 of load testing: list indexes on `incidents` (`created_at, id` and `lower(district), lower(tehsil), created_at, id`), built concurrently by migration `f3a9c2d4b6e1`; the last healthy level rose from 150 to 250 simulated users |
| 2026-11 | Load-testing tooling: Locust scenarios, stepped stress shape, seeding script, slow-query digest and a Round 0 baseline |
| 2026-11 | Dockerfile for the API and a Docker Compose `app` profile (migrations, then the API limited to 1 CPU and 512 MB) |
| 2026-11 | Prometheus alert rules (`AppDown`, `HighServerErrorRate`, `RepeatedServerErrors`, `HighLatency`) with `promtool` unit tests |
| 2026-11 | Prometheus and Grafana monitoring stack (Docker Compose profile), 15-panel dashboard, token-protected scraping of the Render demo |
| 2026-11 | Resource metrics: database pool, query time, new connections and worker threads; finer latency buckets |
| 2026-11 | Request metrics at `/metrics` (rate, errors, duration), with bounded labels and token protection |
| 2026-11 | Structured JSON logs, request IDs, liveness and readiness endpoints, database connect timeout |
| 2026-10 | Deployed a demo to Render's free tier |
| 2026-10 | Adopted `uv` with a committed lock file; Dependabot now watches Python packages |
| 2026-10 | Added GitHub Actions CI (lint, format check, migrations, tests on PostgreSQL) |
| 2026-10 | Auth hardening: `Role` enum, timing-safe staff login, rate limits on token endpoints, all-session revocation on credential change, connection pool settings |
| 2026-10 | Incident visibility and validation: drafts hidden from other officials, bounded inputs, exact-match admin filters, 422 responses no longer echo input, draft purge script |
| 2026-10 | Photo upload hardening: EXIF/GPS stripped from stored copies, pixel and total-size limits, upload route moved off the event loop |
| 2026-10 | Per-phone OTP throttle; a new OTP invalidates earlier ones |
| 2026-10 | Fixed `users.created_at` being evaluated once at import time (migration included) |
| 2026-10 | Startup validation of security settings; configurable rate-limit storage |
| 2026-10 | Declared runtime dependencies, removed unused user routes, bound PostgreSQL to localhost |
| 2026-10 | Initial backend: OTP and staff authentication, refresh tokens, incident reporting with photos, migrations |

## Maintaining this README

When a pull request changes behavior, update these sections in the same pull request:

- **What is implemented** and **API endpoints**: new or changed endpoints, roles and rules.
- **Configuration**: every new or changed setting, with its default. Also update `.env.example`.
- **Rate limiting**: new or changed limits.
- **Database and migrations**: new tables or migration steps others must run.
- **Observability**: new metrics, dashboard panels, alert rules or log fields.
- **Production deployment (AWS)**: changes to hosting, the Compose file, the Caddyfile or environment variables.
- **Known limitations** and **Roadmap**: remove what you finished, add what you learned.
- **Change log**: one line for the change.

A write-up of the three rounds, with the evidence and the results, is in [docs/performance-case-study.md](docs/performance-case-study.md).