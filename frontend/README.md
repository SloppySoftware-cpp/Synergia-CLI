# Synergia CLI — frontend

React / Vite / Tailwind dashboard for organization-wide Claude Code usage: enrollment, actual
subscription limits, observed consumption, resources and settings. Heavy time-series charts stay in
**Grafana** (linked from the sidebar, opened in the matching light or dark theme).

## Design

Light theme by default, with dark and system options (stored in this browser as `synergia.theme`).
Colors are CSS variables in `src/index.css` mapped to Tailwind tokens in `tailwind.config.js`
(`canvas`, `sidebar`, `card`, `line`, `ink`, `muted`, `accent`, `ok`, `warn`, `crit`); change them
there only. Serif headings (Source Serif 4), sans-serif body (Inter), both bundled, no external font
requests. Lucide icons. Reusable components are in `src/ui.jsx`.

Contrast: body and secondary text meet WCAG AA on all surfaces. Accent and warning colors used as
text use darker variants (`accent-ink`, `warn-ink`). White text on the primary accent button is
3.1:1, below AA for small text; switch `--c-accent` to the darker accent if that matters.

## Views

Collapsible sidebar with a connection indicator; hash routes (`#/users` and so on).

- **Overview**: fleet counts (registered, connected, reporting, stale, near limits), highest
  subscription usage, telemetry pipeline health, recent alerts, observed consumption.
- **Users**: employees with department, plan, five-hour and weekly used / left / reset, observed
  tokens, last report and status; search, sort and filters. Row opens details (regenerate
  invitation, revoke, offboard). Telemetry-only accounts can still be mapped to a label.
- **Limits**: actual subscription limits per account with 7-day history and org trend, kept separate
  from OpenTelemetry consumption. Unknown is shown as Unknown, never as zero.
- **Enrollment**: four-step wizard (employee information; account and monitoring authorization;
  generate invitation and download a one-file setup (`Synergia-Setup.cmd` or `synergia-setup.sh`, no SSH needed); installation and connection verification with live status polling) and
  the enrollment directory. The token is shown once and never stored in the browser.
- **Resources**: registered compute; **Connect** shows `ssh <alias>` for the user's own SSH identity.
  It never connects anyone to another employee's Claude session.
- **Settings**: API connection and key (this browser only), appearance, alert thresholds and
  channel (admin), privacy notes.

## Demo vs live

The unauthenticated LAN origin is **demo-only**: on any non-loopback, non-HTTPS
origin the app forces demo mode (clearly banner-labelled, synthetic data, live
controls disabled). Live data requires a private origin — loopback via the SSH
tunnel, or authenticated HTTPS. It never shows synthetic data as live, and
missing telemetry renders as **Unknown**, not zero. Auto-refreshes every 20 s. Viewers see masked emails and no admin actions.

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
