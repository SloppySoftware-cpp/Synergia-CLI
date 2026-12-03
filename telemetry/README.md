# Synergia CLI — Claude Code usage telemetry

Centralized, metrics-only monitoring of Claude Code usage across the
organization, built on Claude Code's native OpenTelemetry support. It records
**observed consumption** (tokens, cost estimate, sessions, active time), never
prompts, responses, tool content, or logs.

## What this measures, and what it does not

| Signal | Source | Status |
|---|---|---|
| Token consumption (input / output / cacheRead / cacheCreation), by user and model | Claude Code OTel metrics | Working |
| Estimated API-equivalent cost (USD, client-side list price) | `claude_code.cost.usage` | Working, **estimate only** |
| Session count, active time, code edits, commits, PRs | Claude Code OTel metrics | Working |
| **Actual subscription quota % and reset times** | status-line collector (`koinos/quota_probe.py`) | **Unknown on Team** |

Two things are deliberately kept separate and must not be conflated:

- **Observed consumption** (this stack): what was spent. Always a measurement of
  the past, exported by each user's own authenticated Claude Code session.
- **Subscription quota / availability** (the `koinos` status-line pilot): how much
  entitlement remains. Claude Code exposes `rate_limits` only for **Pro, Max, and
  Ultra**. INGSOL is on the **Team** plan, so quota windows are empty and must be
  shown as *Unknown*, never as zero usage or as spare capacity.

Estimated cost is a client-side figure at list price; it is not a bill, and not
remaining entitlement.

## Verified facts (checked 2026-12-03 on this host)

- Claude Code **2.1.335** on the **Team** plan **does** emit OTel metrics. A live
  test session produced `claude_code_session_count`, `claude_code_token_usage`
  (4 token types), `claude_code_cost_usage`, and `claude_code_active_time_total`,
  all carrying `organization_id` and `user_account_uuid`.
- OpenTelemetry export is **not plan-gated** in Anthropic's docs — the only hard
  requirement is `CLAUDE_CODE_ENABLE_TELEMETRY=1`. (Quota and the Analytics API
  *are* plan-gated; OTel is client-side self-instrumentation, which is why it
  works where those do not.)
- Claude Code sends `user.email` whenever available with **no client switch**, so
  the collector drops it (see `collector-config.yaml`). The retained identifier is
  `user.account_uuid` / `organization.id`.
- Default metric temporality is **delta**; the Prometheus exporter needs
  **cumulative**, so clients set
  `OTEL_EXPORTER_OTLP_METRICS_TEMPORALITY_PREFERENCE=cumulative`.

## Components and ports

| Service | Image | Port (host) | Exposure |
|---|---|---|---|
| OTel Collector (contrib) | `synergia/otel-collector:0.116.0` (rebuilt, see below) | 4317 gRPC, 4318 HTTP | `OTLP_BIND_ADDR`, default 127.0.0.1 |
| Prometheus | `prom/prometheus:v3.1.0` | 9090 | `BIND_ADDR`, default 127.0.0.1 |
| Grafana | `grafana/grafana:11.4.0` | 5190 | `BIND_ADDR`, default 127.0.0.1 |

The collector image is built from `collector.Dockerfile`: it rehosts the pinned
upstream `otelcol-contrib` binary on a glibc base, because the upstream minimal
image is missing the ELF loader (`/lib64/ld-linux-x86-64.so.2`) on this host and
otherwise fails to start. Same binary, same version.

Everything binds to **loopback** by default. The Synergia frontend (5186) and
backend API (8000) are separate services (see repository root); this directory is
only the telemetry infrastructure.

## Deploy

```bash
cd telemetry
cp .env.example .env            # then set a strong GRAFANA_ADMIN_PASSWORD
docker compose up -d --build
docker compose ps               # all three should become healthy
```

- Prometheus: http://127.0.0.1:9090 (over an SSH tunnel for remote access)
- Grafana:    http://127.0.0.1:5190 — dashboard **Synergia CLI → Claude Code Usage**

To reach the UIs from a workstation, tunnel; do not open these ports on the LAN:

```bash
ssh -N -L 5190:127.0.0.1:5190 -L 9090:127.0.0.1:9090 <you>@192.168.70.32
```

## Enrol one Claude Code account

On the machine where the authorized user runs Claude Code:

```bash
# Linux / macOS
telemetry/setup/enable-telemetry.sh --endpoint http://127.0.0.1:4318 --team DigitalX
```
```powershell
# Windows
telemetry\setup\enable-telemetry.ps1 -Endpoint http://127.0.0.1:4318 -Team DigitalX
```

The script backs up and merges `~/.claude/settings.json` (never overwrites other
settings), setting metrics-only telemetry. Start Claude Code, send one prompt,
and confirm `claude_code_session_count` appears in Prometheus. Revert with
`--disable` / `-Disable`.

`setup/managed-settings.example.json` is the template for org-wide rollout via the
managed settings file (`/etc/claude-code/managed-settings.json` on Linux/macOS,
`C:\ProgramData\ClaudeCode\managed-settings.json` on Windows). **Do not deploy
managed settings without administrator approval**; a managed policy overrides
user settings for everyone.

## Privacy and security posture

- **Metrics only.** No logs/traces pipeline; `OTEL_LOGS_EXPORTER=none` on clients.
  Every content-logging switch (`OTEL_LOG_USER_PROMPTS`, `OTEL_LOG_TOOL_DETAILS`,
  `OTEL_LOG_RAW_API_BODIES`, …) is left at its default (off) and never set.
- **`user.email` is dropped** at the collector. `OTEL_METRICS_INCLUDE_REPOSITORY`
  is left off, so repository names are not exported.
- **Loopback by default.** For remote employees, terminate **authenticated TLS**
  in a reverse proxy in front of the collector; do not expose 4317/4318 on a
  plaintext LAN. Until that proxy exists, keep ingestion same-host or tunnelled.
- Change `GRAFANA_ADMIN_PASSWORD`; Grafana anonymous access and sign-up are off.
- **Employee monitoring** carries notice/consent obligations that differ by
  jurisdiction (INGSOL operates in IN/US/UK/UAE; the UK in particular expects
  prior notice and often a DPIA). Confirm the HR/legal basis before enrolling real
  users. This stack is a technical capability, not that authorization.

## Metric reference (Prometheus names)

Suffixes are disabled, so names are the dotted metric with dots as underscores:

| Prometheus metric | Key labels |
|---|---|
| `claude_code_token_usage` | `type` (input/output/cacheRead/cacheCreation), `model`, `user_account_uuid`, `organization_id`, `session_id`, `terminal_type` |
| `claude_code_cost_usage` | `model`, `user_account_uuid`, … |
| `claude_code_session_count` | `user_account_uuid`, `start_type` |
| `claude_code_active_time_total` | `type` (user/cli), `user_account_uuid` |
| `claude_code_lines_of_code_count` | `type` (added/removed), `model` |
| `claude_code_commit_count`, `claude_code_pull_request_count` | `user_account_uuid` |
| `claude_code_code_edit_tool_decision` | `tool_name`, `decision`, `language` |

All are cumulative counters: use `sum(...)` for totals and `increase(...[1d])` for
trends. A missing series means *no telemetry*, which the UI shows as **Unknown**,
not zero.

## Operations

```bash
docker compose logs -f otel-collector      # collector health
docker compose restart otel-collector      # reload after editing the config
docker compose down                         # stop (volumes persist)
docker compose down -v                      # stop and delete stored metrics
```
