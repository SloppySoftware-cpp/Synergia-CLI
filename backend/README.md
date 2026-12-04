# Synergia CLI — usage API (FastAPI)

Reads Claude Code OpenTelemetry metrics from Prometheus (the `telemetry/` stack)
and the enrollment / resource store, and serves authenticated JSON for the
Synergia frontend. It distinguishes observed consumption, estimated cost, and
subscription quota, and reports missing telemetry as `null` (Unknown), never 0.

## Endpoints

| Method | Path | Role | Purpose |
|---|---|---|---|
| GET | `/api/health` | none | Liveness + Prometheus reachability |
| GET | `/api/users` | viewer | Enrolled users + account UUIDs seen in telemetry |
| GET | `/api/usage/summary` | viewer | Org totals: tokens by type, cost, sessions, active time/users |
| GET | `/api/usage/users` | viewer | Per-user consumption |
| GET | `/api/usage/models` | viewer | Per-model consumption |
| GET | `/api/usage/history` | viewer | Daily/weekly trend (date range) |
| GET | `/api/usage/quota` | viewer | Statusline snapshot quota (empty on Team; see `/api/quota`) |
| GET | `/api/quota` | viewer | Actual 5-hour / weekly limits per account, from the quota agent |
| GET | `/api/usage/windows` | viewer | Observed OTel tokens/cost in rolling 5h and 7d (not quota) |
| GET | `/api/resources` | viewer | Registered compute inventory |
| POST | `/api/users` | admin | Enrol / map an account |
| DELETE | `/api/users/{uuid}` | admin | Remove enrollment |
| POST | `/api/resources` | admin | Register a resource |
| POST | `/api/quota/observations` | reporter or admin | Quota agent ingest (key bound to one email) |

Filters (`user`, `model`, `team`) apply to the usage endpoints; `start`/`end`
(ISO date) apply to `/api/usage/history`. Totals are cumulative "observed to
date" (so a series the collector has expired for an idle user still counts, via
`last_over_time`); the date range drives the history trend.

## Auth & RBAC

`X-API-Key` header. Keys and roles come from `SYNERGIA_API_KEYS`
(`key:role,key:role`, roles `admin`/`viewer`). Comparison is constant-time, the
API fails closed when no keys are set, and filter values are validated to block
PromQL injection. No credentials, secrets, or raw telemetry payloads are exposed.

## Run

```bash
cd backend
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env            # set SYNERGIA_API_KEYS (strong random keys)
SYNERGIA_API_KEYS="$(python -c 'import secrets;print(secrets.token_urlsafe(32))'):admin" \
  uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Bind loopback only; reach it over the SSH tunnel or an authenticated HTTPS proxy.

## Test

```bash
.venv/bin/python test_api.py     # offline, Prometheus mocked
```

## Persistence

Enrollment and resource inventory use a JSON store (`SYNERGIA_DATA_DIR`), holding
metadata only (labels, teams, account UUIDs, SSH aliases) — never passwords or
tokens. Swap `app/store.py` for PostgreSQL (the INGSOL standard DB) behind the
same methods when production persistence is needed; the API surface is unchanged.
