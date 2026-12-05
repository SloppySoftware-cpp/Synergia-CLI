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
| POST | `/api/quota/observations` | reporter or admin | Quota agent ingest (loopback; bearer credential or legacy bound key) |
| GET | `/api/whoami` | viewer | Role of the presented key |
| GET | `/api/employees` | viewer | Employees with enrollment, reporting and quota status (emails masked for viewers) |
| GET | `/api/employees/{id}` | viewer | One employee |
| POST | `/api/employees` | admin | Register; returns a single-use invitation once |
| PATCH | `/api/employees/{id}` | admin | Edit details |
| POST | `/api/employees/{id}/invitation` | admin | Regenerate invitation (revokes the previous one) |
| POST | `/api/employees/{id}/revoke` | admin | Revoke all credentials and open invitations |
| DELETE | `/api/employees/{id}?purge_history=` | admin | Offboard (optionally delete quota history) |
| GET | `/api/employees/{id}/audit` | admin | Audit trail for one employee |
| POST | `/api/onboarding/script` | admin | Render a personalised installer for a still-valid invitation |
| GET | `/api/fleet` | viewer | Registered / connected / reporting / stale / near-limit counts |
| GET | `/api/onboarding/readiness` | viewer | Gateway, certificate, approved networks, firewall (from provisioning), office connections; refused addresses for admins |
| GET | `/api/telemetry/health` | viewer | Database, Prometheus, collector and gateway health |
| GET | `/api/quota/history?employee_id=&hours=` | viewer | Actual quota history and reset events |
| GET | `/api/quota/trend?hours=` | viewer | Org-wide hourly average/peak of actual quota |
| GET | `/api/alerts` | viewer | Alert events |
| GET/PUT | `/api/alerts/config` | viewer / admin | Thresholds, staleness, cooldown, channel |
| POST | `/api/alerts/test` | admin | Send a test notification (no employee data) |
| GET | `/api/audit` | admin | Audit log |

### Ingestion gateway (`app/gateway.py`: HTTPS 192.168.70.32:8443, HTTP 127.0.0.1:8787)

The only service meant for employee machines. Serves nothing else (no docs, no reads).
Listeners: `SYNERGIA_GATEWAY_HOST/_PORT` (plain HTTP, loopback only) and
`SYNERGIA_GATEWAY_TLS_HOST/_TLS_PORT` with `_TLS_CERT/_TLS_KEY` (HTTPS). Any non-loopback listener
requires TLS and `SYNERGIA_GATEWAY_ALLOWED_CIDRS`; requests from other networks get 403.
`POST /api/onboarding/script` returns one self-contained setup file (`Synergia-Setup.cmd` or
`synergia-setup.sh`) embedding the agent, the single-use token and, when
`SYNERGIA_INGEST_TRUST_FILE` is set, the pinned gateway certificate.

| Method | Path | Auth | Purpose |
|---|---|---|---|
| GET | `/healthz` | none | Liveness |
| POST | `/ingest/v1/preflight` | none (optional token) | Installer check before the disclosure: network, TLS, invitation state, signed-in account. Never consumes the invitation |
| POST | `/ingest/v1/enroll` | single-use enrollment token | Exchange for an account-bound reporter credential. The same computer may re-send a just-used token for 15 minutes (lost response); the earlier credential is revoked |
| POST | `/ingest/v1/quota` (alias `/api/quota/observations`) | reporter credential | Actual quota observation |
| POST | `/ingest/v1/metrics` | reporter credential | Claude Code OTLP/JSON metrics, identity-checked, forwarded to the collector |
| GET | `/ingest/v1/status` | reporter credential | Own enrollment status |
| POST | `/ingest/v1/rotate` | reporter credential | Rotate own credential (10-minute grace for the old one) |
| POST | `/ingest/v1/deactivate` | reporter credential | Self-revoke (uninstall) |
| GET | `/ingest/v1/agent.py`, `install.sh`, `install.ps1` | none | Installer files (no secrets; agent SHA-256 in `X-Content-SHA256`) |

Identity rules: the credential decides who a report belongs to. Email, organization and
account UUID inside a report are only compared with the enrollment, and any mismatch is
rejected (403) and audited. The account UUID is bound on first verified telemetry and cannot
be claimed by another employee. `user.email` is stripped before metrics reach the collector.

Filters (`user`, `model`, `team`) apply to the usage endpoints; `start`/`end`
(ISO date) apply to `/api/usage/history`. Totals are cumulative "observed to
date" (so a series the collector has expired for an idle user still counts, via
`last_over_time`); the date range drives the history trend.

## Persistence and migration

`SYNERGIA_DATABASE_URL` selects PostgreSQL (`postgresql://...`, deployed as `synergia-postgres`
on 127.0.0.1:5433, see `deploy/postgres/`) or SQLite (default `data/synergia.db`). On first start the
old JSON store (`users.json`, `resources.json`, `quota.json`) is imported once; the files are left in
place as a backup. Credentials and invitation tokens are stored only as HMAC-SHA256 with
`SYNERGIA_SECRET_PEPPER` (required when `SYNERGIA_ENV=production`).

## Auth & RBAC

`X-API-Key` header. Keys and roles come from `SYNERGIA_API_KEYS`
(`key:role,key:role`, roles `admin`/`viewer`). Comparison is constant-time, the
API fails closed when no keys are set, and filter values are validated to block
PromQL injection. No credentials, secrets, or raw telemetry payloads are exposed.

Ingest authentication (`/api/quota/observations`, gateway routes) accepts, in order:
1. A per-employee reporter credential (`Authorization: Bearer syn_rep_...`), issued only by
   exchanging a single-use enrollment token (24 h) and valid 180 days; rotatable and revocable.
2. Legacy `SYNERGIA_REPORTER_KEYS` (`key:email`). Unbound legacy keys are refused when
   `SYNERGIA_ENV=production`.

Registration, invitation and onboarding-script responses carry `Cache-Control: no-store` and are the
only responses that ever contain a token, once. Viewers see masked emails. Every admin action,
enrollment, rotation, revocation and rejected report is written to the audit log with an actor
fingerprint (never the key). Rate limits: enroll 10/min per IP, quota 30/min per employee,
rotate 3/h.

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
PYTHONPATH=. .venv/bin/python test_api.py          # 34 checks: existing endpoints
PYTHONPATH=. .venv/bin/python test_enrollment.py   # 100 checks: enrollment, gateway, alerts, migration
# Against PostgreSQL: SYNERGIA_TEST_DATABASE_URL=postgresql://.../synergia_test
../backend/.venv/bin/python ../telemetry/setup/tests/test_installer_e2e.py  # 26 checks, install.sh
../backend/.venv/bin/python ../telemetry/setup/tests/test_https_setup_e2e.py # 27 checks, one-file HTTPS setup
```
