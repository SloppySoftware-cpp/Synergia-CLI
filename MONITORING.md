# Synergia CLI — Claude Code usage monitoring platform

Centralized, consent-based monitoring of Claude Code usage across INGSOL, built
on Claude Code's native OpenTelemetry support. Verified working on the **Team**
plan (2026-12-03). It records observed consumption only — no prompts, responses,
tool content, logs, or credentials.

## Architecture

```
Each employee's Claude Code  --OTLP/http-->  OTel Collector (scrub user.email)
        (metrics only)                              |
                                                     v
                                               Prometheus (90d)
                                            /                 \
                                   Grafana (charts)     Synergia API (FastAPI)
                                                               |
                                                        Synergia frontend
```

Three layers, each independently deployable and reversible:

| Layer | Location | Deploy | Binds |
|---|---|---|---|
| Telemetry stack (Collector, Prometheus, Grafana) | `telemetry/` | `docker compose up -d --build` | loopback |
| Usage API (FastAPI) | `backend/` | `deploy/synergia-api.service` | 127.0.0.1:8000 |
| Frontend (React) | `frontend/` | `deploy/synergia-web-*.service` | 127.0.0.1:5186 (live) / 192.168.70.32:5186 (demo) |

See `telemetry/README.md`, `backend/README.md`, and `frontend/README.md` for each.

## Deploy order (on 192.168.70.32)

1. **Telemetry**: `cd telemetry && cp .env.example .env` (set a strong Grafana
   password) `&& docker compose up -d --build`. `restart: unless-stopped` plus
   Docker-on-boot makes it survive reboot.
2. **Enrol one account** on a machine running Claude Code:
   `telemetry/setup/enable-telemetry.sh --endpoint http://127.0.0.1:4318`. Start
   Claude Code, send a prompt, confirm `claude_code_session_count` in Prometheus.
3. **Backend**: create `~/.config/synergia/synergia.env` (mode 600) with
   `SYNERGIA_API_KEYS`, `SYNERGIA_PROMETHEUS_URL`, `SYNERGIA_DATA_DIR`, and
   optionally `SYNERGIA_QUOTA_SNAPSHOT`. Then install the user units:
   ```bash
   cp deploy/synergia-api.service deploy/synergia-web-live.service \
      deploy/synergia-web-preview.service ~/.config/systemd/user/
   systemctl --user daemon-reload
   systemctl --user enable --now synergia-api synergia-web-live synergia-web-preview
   loginctl enable-linger "$USER"   # so user services survive logout / reboot
   ```
4. **Reach it** (no plaintext employee data on the LAN):
   ```bash
   ssh -N -L 5186:127.0.0.1:5186 -L 8000:127.0.0.1:8000 \
          -L 5190:127.0.0.1:5190 -L 9090:127.0.0.1:9090 you@192.168.70.32
   ```
   Open `http://127.0.0.1:5186` and paste your API key in Settings. The API
   server defaults to `http://127.0.0.1:8000` (an `/api` suffix is accepted).
   The LAN URL `192.168.70.32:5186` stays **demo-only** (the app forces demo mode
   on any non-loopback origin).

For real org-wide, remote ingestion, terminate authenticated TLS in a reverse
proxy in front of the collector and swap the loopback binds for that proxy. Do
not open 4317/4318/5186/8000/5190/9090 on the LAN with live data.

## Integration with the existing Synergia prototype (section 9)

Everything from the existing pilot is retained and unchanged: the one-time SSH
setup and saved-workspace launcher, VS Code launch, Claude Code initialization,
fresh/continue selection, the `koinos` subscription-quota status-line collector,
and the MIT license. The running `koinos/pilot` service on 5176 is untouched.

- **Quota stays separate from consumption.** `/api/usage/quota` reads only the
  sanitized `koinos/quota_probe.py` snapshot (`SYNERGIA_QUOTA_SNAPSHOT`) and
  reports Unknown on Team; it is never mixed with OTel consumption metrics.
- **SSH Connect** uses each person's own authorized SSH identity. No personal
  Claude session, OAuth token, or subscription credential is shared or rotated.

## Actual subscription limits (Team plan)

Claude Team members' five-hour and weekly limits cannot be fetched from any Anthropic
admin or analytics API, and the statusline `rate_limits` field is documented for Pro/Max only. Each
user's own Claude Code does expose them: `claude -p "/usage" --output-format stream-json --verbose`
returns a `usage_report.rate_limits` object (documented in the Agent SDK reference as experimental).
The quota agent runs that command on each workstation and pushes only whitelisted fields.

- **Agent:** `telemetry/setup/synergia-quota-agent.py` (stdlib Python; Linux, macOS, Windows). No
  arguments = dry run that prints the observation. `--push URL` posts it with the key from the
  `SYNERGIA_REPORTER_KEY` environment variable. Plain HTTP is refused except to loopback.
- **What it sends:** account email, org id/name, subscription type, and per limit: kind, percent,
  reset time, severity. No tokens, cookies, prompts, or credentials. The probe disables its own
  telemetry and session persistence, so it does not add OTel sessions or transcripts.
- **Keys:** `SYNERGIA_REPORTER_KEYS=key=email,...` in `~/.config/synergia/synergia.env`. Reporter keys
  can only write quota observations and are bound to one account email; they cannot read any data.
  The existing admin/viewer keys are unchanged (an admin key may also ingest).
- **Schedule (this host):** `deploy/synergia-quota-agent.service` + `.timer`, every 15 minutes,
  reading only `~/.config/synergia/quota-agent.env` (mode 600). Install:
  `cp deploy/synergia-quota-agent.* ~/.config/systemd/user/ && systemctl --user daemon-reload && systemctl --user enable --now synergia-quota-agent.timer`.
  Each probe costs zero tokens.
- **API:** `POST /api/quota/observations` (reporter/admin), `GET /api/quota` (viewer). Reports older
  than `SYNERGIA_QUOTA_STALE_SECONDS` (default 1800) are marked stale; once a limit's reset time
  passes its old percent is withheld (Unknown) until the next report.
- **Joining to users:** a quota account matches an enrolled user by email. Enroll the account UUID
  with the work email to show the label on both panels.
- **Observed consumption:** `GET /api/usage/windows` gives rolling 5-hour and 7-day OTel token and cost
  totals. These are not quota; Anthropic publishes no token budget for subscription limits.

Do not set `SYNERGIA_PORT`/`SYNERGIA_HOST` in the shared env file: the pre-existing `synergia-live`
pilot reads the same file and would take port 8000 from the API.

## Go / no-go

- **GO** for consumption monitoring: verified end-to-end on Team (tokens, cost
  estimate, sessions, active time, per user/model), PII (`user.email`) scrubbed.
- **Unknown, not GO or NO-GO**, for real-time subscription quota on Team: no
  Anthropic interface exposes it; shown as Unknown by design.
- **NO-GO** for anything implying credential sharing, session rotation, or
  treating low usage as spare entitlement.
- **Before enrolling real employees**, confirm the notice/consent basis under the
  relevant INGSOL entity's law (IN/US/UK/UAE; the UK typically expects prior
  notice and often a DPIA). This platform is the capability, not that approval.
