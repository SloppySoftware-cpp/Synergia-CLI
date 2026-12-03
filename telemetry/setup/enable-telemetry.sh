#!/usr/bin/env bash
# Synergia CLI — enable Claude Code usage telemetry for ONE user (Linux/macOS).
#
# Safely merges an `env` block into ~/.claude/settings.json (metrics only, no
# prompts/responses/logs). It backs up the existing file and preserves every
# other setting. It does NOT touch system-wide managed settings.
#
# Usage:
#   ./enable-telemetry.sh [--endpoint URL] [--team NAME] [--disable]
#
#   --endpoint URL   OTLP HTTP endpoint. Default: http://127.0.0.1:4318
#                    For a remote collector use an authenticated https:// URL.
#   --team NAME      Optional team label, added as an OTEL resource attribute.
#   --disable        Remove the Synergia telemetry keys again (restores quiet).
set -euo pipefail

ENDPOINT="http://127.0.0.1:4318"
TEAM=""
DISABLE=0
while [ $# -gt 0 ]; do
  case "$1" in
    --endpoint) ENDPOINT="$2"; shift 2;;
    --team) TEAM="$2"; shift 2;;
    --disable) DISABLE=1; shift;;
    -h|--help) grep '^#' "$0" | sed 's/^# \{0,1\}//'; exit 0;;
    *) echo "Unknown argument: $1" >&2; exit 2;;
  esac
done

SETTINGS="${HOME}/.claude/settings.json"
mkdir -p "${HOME}/.claude"
[ -f "$SETTINGS" ] || echo '{}' > "$SETTINGS"
BACKUP="${SETTINGS}.synergia-bak-$(date +%Y%m%d%H%M%S)"
cp "$SETTINGS" "$BACKUP"

case "$ENDPOINT" in
  https://*) : ;;
  http://127.0.0.1:*|http://localhost:*) : ;;
  http://*) echo "WARNING: $ENDPOINT is plaintext and not loopback. Employee usage data would cross the network unencrypted. Use an authenticated https:// endpoint instead." >&2;;
esac

ENDPOINT="$ENDPOINT" TEAM="$TEAM" DISABLE="$DISABLE" SETTINGS="$SETTINGS" python3 - <<'PY'
import json, os, sys

path = os.environ["SETTINGS"]
with open(path, encoding="utf-8") as f:
    cfg = json.load(f)
if not isinstance(cfg, dict):
    sys.exit("settings.json is not a JSON object; aborting without changes.")

env = cfg.get("env")
if not isinstance(env, dict):
    env = {}

# Keys this script manages. Metrics only; all content-logging switches are left
# at their safe (off) defaults and never set here.
managed = {
    "CLAUDE_CODE_ENABLE_TELEMETRY": "1",
    "OTEL_METRICS_EXPORTER": "otlp",
    "OTEL_LOGS_EXPORTER": "none",
    "OTEL_EXPORTER_OTLP_PROTOCOL": "http/protobuf",
    "OTEL_EXPORTER_OTLP_ENDPOINT": os.environ["ENDPOINT"],
    "OTEL_METRIC_EXPORT_INTERVAL": "60000",
    "OTEL_EXPORTER_OTLP_METRICS_TEMPORALITY_PREFERENCE": "cumulative",
    "OTEL_METRICS_INCLUDE_ACCOUNT_UUID": "true",
    "OTEL_METRICS_INCLUDE_SESSION_ID": "true",
}
team = os.environ.get("TEAM", "").strip()
if team:
    managed["OTEL_RESOURCE_ATTRIBUTES"] = "team.name=" + team

if os.environ["DISABLE"] == "1":
    for k in list(managed) + ["OTEL_RESOURCE_ATTRIBUTES"]:
        env.pop(k, None)
    action = "disabled"
else:
    env.update(managed)
    action = "enabled"

if env:
    cfg["env"] = env
else:
    cfg.pop("env", None)

with open(path, "w", encoding="utf-8") as f:
    json.dump(cfg, f, indent=2)
    f.write("\n")
print("Telemetry " + action + " in " + path)
PY

echo "Backup written to: $BACKUP"
if [ "$DISABLE" = "0" ]; then
  cat <<EOF

Metrics endpoint: $ENDPOINT  (metrics only; no prompts, responses, or logs)
Verify: start Claude Code, send one prompt, then confirm data arrives
in Grafana (Synergia CLI dashboard) or Prometheus (claude_code_session_count).
Revert any time: ./enable-telemetry.sh --disable
EOF
fi
