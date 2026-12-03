#!/usr/bin/env bash
# Loopback-only live dashboard. Adds data sources only when they are configured.
set -euo pipefail
cd "$(dirname "$0")/.."
args=(--bind 127.0.0.1 --port "${SYNERGIA_PORT:-5176}")
snap="${SYNERGIA_SNAPSHOT:-$HOME/.synergia/quota-snapshot.json}"
[[ -r "$snap" ]] && args+=(--snapshot "$snap")
if [[ -n "${ANTHROPIC_ANALYTICS_KEY:-}" ]]; then args+=(--analytics enterprise)
elif [[ -n "${ANTHROPIC_ADMIN_KEY:-}" ]]; then args+=(--analytics console); fi
exec python3 koinos/pilot/serve.py "${args[@]}"
