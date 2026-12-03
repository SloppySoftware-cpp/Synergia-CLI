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
   Open `http://127.0.0.1:5186`, set the API base to `http://127.0.0.1:8000/api`
   and your API key in Settings. The LAN URL `192.168.70.32:5186` stays
   **demo-only** (the app forces demo mode on any non-loopback origin).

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
