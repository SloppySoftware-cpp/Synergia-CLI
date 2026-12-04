#!/usr/bin/env bash
# Synergia ingestion gateway. Host/port come from the unit file (not the shared
# env file). Non-loopback binding is refused unless TLS cert and key are set.
set -euo pipefail
cd "$(dirname "$0")/../backend"
exec .venv/bin/python -m app.gateway
