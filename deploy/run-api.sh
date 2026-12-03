#!/usr/bin/env bash
# Synergia CLI usage API, loopback only. Reach it over an SSH tunnel or an
# authenticated HTTPS proxy; never bind it to the LAN with real employee data.
set -euo pipefail
cd "$(dirname "$0")/../backend"
exec .venv/bin/uvicorn app.main:app \
  --host "${SYNERGIA_HOST:-127.0.0.1}" \
  --port "${SYNERGIA_PORT:-8000}"
