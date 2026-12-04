# Synergia CLI — frontend

Dark-themed React / Vite / Tailwind dashboard for Claude Code usage. Lean by
design: it renders the organization overview, per-user utilization, enrollment,
resource inventory, telemetry connection status, and settings, and deep-links to
**Grafana** for the heavy time-series charts (no duplication).

## Views

- **Overview** — total tokens, estimated cost, sessions, active users, token-type
  and per-model breakdown, last observed activity.
- **Users** — searchable, sortable per-user table with in/out/cache split and an
  Enrol action for accounts seen in telemetry but not yet enrolled.
- **Enrollment** — enrol/remove accounts (admin), map account UUID to label/team.
- **Resources** — registered compute; **Connect** copies `ssh <alias>` so each
  person connects with their own authorized SSH identity (no shared sessions).
- **Settings** — API base URL, API key (stored in this browser only), Grafana URL,
  demo toggle, and a connection test.

## Limits tab

Two separate panels: **Subscription limits (actual)**, as reported by each user's Claude Code via the
quota agent, with freshness and reset handling; and **Observed consumption (OpenTelemetry, not quota)** for
rolling 5h/7d windows. Demo mode labels both as synthetic.

## Demo vs live

The unauthenticated LAN origin is **demo-only**: on any non-loopback, non-HTTPS
origin the app forces demo mode (clearly banner-labelled, synthetic data, live
controls disabled). Live data requires a private origin — loopback via the SSH
tunnel, or authenticated HTTPS. It never shows synthetic data as live, and
missing telemetry renders as **Unknown**, not zero. Auto-refreshes every 20 s.

## Build & serve

```bash
cd frontend
npm install
npm run build          # outputs dist/
# dev with API proxy:
npm run dev            # http://127.0.0.1:5186  (proxies /api -> :8000)
```

For live use over the tunnel, open `http://127.0.0.1:5186`, then in **Settings**
paste your API key (the API server defaults to `http://127.0.0.1:8000`, with or without `/api`; the
backend's CORS allows the loopback frontend origin).
