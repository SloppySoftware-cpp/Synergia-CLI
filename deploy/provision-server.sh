#!/usr/bin/env bash
# One-time (and safe to repeat) server provisioning for Synergia employee onboarding.
#
#   deploy/provision-server.sh                      # INGSOL defaults
#   deploy/provision-server.sh --network 10.5.0.0/24  # add another approved office network
#   deploy/provision-server.sh --dry-run            # show what would change
#
# What it does (idempotent; re-run after every update or redeploy):
#   1. Approved office networks: existing entries + INGSOL defaults + --network values
#      (private ranges, /16 or smaller only). Nothing is ever removed.
#   2. Gateway TLS certificate: created if missing (pinned by every setup file).
#   3. Gateway settings in ~/.config/synergia/gateway.env, public URL in backend.env.
#   4. systemd user units installed and enabled; lingering so they start at boot.
#   5. Firewall (ufw): one rule per approved network, port 8443 on the gateway address only.
#      Needs sudo once (password prompt). Existing and unrelated rules are left untouched;
#      ufw is never enabled, disabled or reset by this script.
#   6. Restarts the gateway/API only if something changed, then verifies and records the
#      result in ~/.config/synergia/provision-state.json (shown on the dashboard).
#
# After this, enrolling an employee needs no networking work: register them in the
# dashboard, send their setup file, they run it and type YES.
set -euo pipefail

IP="192.168.70.32"
PORT="8443"
DEFAULT_NETWORKS="192.168.20.0/24,192.168.70.0/24"   # INGSOL office networks (IT approval required)
EXTRA_NETWORKS=""
DRY_RUN=0
FIREWALL=1
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
CONF="${HOME}/.config/synergia"
TLS_DIR="$CONF/tls"
GW_ENV="$CONF/gateway.env"
BACKEND_ENV="$CONF/backend.env"
STATE="$CONF/provision-state.json"
UNIT_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"

while [[ $# -gt 0 ]]; do
  case "$1" in
    --ip) IP="$2"; shift 2 ;;
    --port) PORT="$2"; shift 2 ;;
    --network) EXTRA_NETWORKS="${EXTRA_NETWORKS:+$EXTRA_NETWORKS,}$2"; shift 2 ;;
    --no-firewall) FIREWALL=0; shift ;;
    --dry-run) DRY_RUN=1; shift ;;
    -h|--help) sed -n '2,22p' "$0"; exit 0 ;;
    *) echo "Unknown argument: $1" >&2; exit 2 ;;
  esac
done

say()  { printf '\n==> %s\n' "$*"; }
ok()   { printf '    OK    %s\n' "$*"; }
note() { printf '    NOTE  %s\n' "$*"; }
die()  { printf '\nERROR: %s\n' "$*" >&2; exit 1; }
run()  { if [[ $DRY_RUN -eq 1 ]]; then printf '    would run: %s\n' "$*"; else "$@"; fi; }

[[ $EUID -ne 0 ]] || die "Run as the Synergia service user (not root). sudo is used only for the firewall."
[[ "$IP" =~ ^[0-9]{1,3}(\.[0-9]{1,3}){3}$ ]] || die "--ip must be an IPv4 address"
[[ "$PORT" =~ ^[0-9]+$ ]] || die "--port must be a number"
[[ -x "$REPO/backend/.venv/bin/python" ]] || die "backend/.venv missing; install the backend first (backend/README.md)."
[[ -f "$BACKEND_ENV" ]] || die "$BACKEND_ENV missing (database URL, pepper). Do the initial deployment first (MONITORING.md)."
PY=/usr/bin/python3
CHANGED=0

# ------------------------------------------------------------------ 1. networks
say "Approved office networks"
EXISTING="$( [[ -f "$GW_ENV" ]] && sed -n 's/^SYNERGIA_GATEWAY_ALLOWED_CIDRS=//p' "$GW_ENV" | tail -1 || true)"
NETWORKS="$("$PY" - "$EXISTING" "$DEFAULT_NETWORKS" "$EXTRA_NETWORKS" <<'EOF'
import ipaddress, sys
out = []
for group in sys.argv[1:]:
    for raw in group.split(","):
        raw = raw.strip()
        if not raw:
            continue
        try:
            n = ipaddress.ip_network(raw, strict=False)
        except ValueError:
            sys.exit(f"invalid network: {raw}")
        if not n.is_private or n.prefixlen < 16:
            sys.exit(f"refusing {n}: only private networks of /16 or smaller may be approved")
        if str(n) not in out:
            out.append(str(n))
print(",".join(out))
EOF
)" || die "network list rejected"
for n in ${NETWORKS//,/ }; do ok "$n"; done
[[ -n "$EXISTING" && "$EXISTING" != "$NETWORKS" ]] && note "added to the existing list ($EXISTING)"

# ------------------------------------------------------------------ 2. address and certificate
say "Gateway address and certificate"
if ip -4 -o addr show | grep -q " $IP/"; then
  ok "$IP is configured on this server"
  ip -4 -o addr show | grep " $IP/" | grep -q dynamic && \
    note "$IP is a DHCP lease: reserve it on the DHCP server so setup files keep working"
else
  die "$IP is not an address of this server."
fi
if [[ -f "$TLS_DIR/gateway.pem" ]]; then
  if openssl x509 -noout -ext subjectAltName -in "$TLS_DIR/gateway.pem" 2>/dev/null | grep -q "IP Address:$IP"; then
    ok "certificate for $IP exists (expires $(openssl x509 -enddate -noout -in "$TLS_DIR/gateway.pem" | cut -d= -f2))"
  else
    die "the existing certificate is not for $IP. Renew deliberately: deploy/tls/make-gateway-cert.sh --ip $IP --force"
  fi
else
  run "$REPO/deploy/tls/make-gateway-cert.sh" --ip "$IP" --out "$TLS_DIR"; CHANGED=1
fi

# ------------------------------------------------------------------ 3. configuration files
say "Gateway and API configuration"
set_keys() {  # file, then KEY=VALUE...; preserves every other line; prints "changed" if it wrote
  "$PY" - "$@" <<'EOF'
import os, sys, tempfile
path, pairs = sys.argv[1], dict(a.split("=", 1) for a in sys.argv[2:])
lines = open(path).read().splitlines() if os.path.exists(path) else [
    "# Managed by deploy/provision-server.sh (safe to edit; values are merged, never removed)."]
seen, out = set(), []
for line in lines:
    key = line.split("=", 1)[0]
    if key in pairs and not line.startswith("#"):
        out.append(f"{key}={pairs[key]}"); seen.add(key)
    else:
        out.append(line)
out += [f"{k}={v}" for k, v in pairs.items() if k not in seen]
text = "\n".join(out) + "\n"
if os.path.exists(path) and open(path).read() == text:
    sys.exit(0)
if os.environ.get("DRY_RUN") == "1":
    print(f"    would update {path}"); sys.exit(0)
fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path))
with os.fdopen(fd, "w") as f:
    f.write(text)
os.chmod(tmp, 0o600)
os.replace(tmp, path)
print("changed")
EOF
}
mkdir -p "$CONF"; chmod 700 "$CONF"
export DRY_RUN
r1="$(set_keys "$GW_ENV" "SYNERGIA_GATEWAY_ALLOWED_CIDRS=$NETWORKS" "SYNERGIA_GATEWAY_TLS_HOST=$IP" \
      "SYNERGIA_GATEWAY_TLS_PORT=$PORT" "SYNERGIA_GATEWAY_TLS_CERT=$TLS_DIR/gateway.pem" \
      "SYNERGIA_GATEWAY_TLS_KEY=$TLS_DIR/gateway.key")"
r2="$(set_keys "$BACKEND_ENV" "SYNERGIA_PUBLIC_INGEST_URL=https://$IP:$PORT" \
      "SYNERGIA_INGEST_TRUST_FILE=$TLS_DIR/gateway.pem")"
[[ "$r1" == *changed* || "$r2" == *changed* ]] && CHANGED=1
[[ -n "$r1$r2" ]] && printf '%s\n' "$r1" "$r2" | grep -v '^changed$' | grep -v '^$' || true
ok "$GW_ENV"
ok "$BACKEND_ENV (public URL https://$IP:$PORT)"

# ------------------------------------------------------------------ 4. systemd units
say "Services (systemd user units)"
mkdir -p "$UNIT_DIR"
for unit in synergia-api.service synergia-gateway.service; do
  if ! cmp -s "$REPO/deploy/$unit" "$UNIT_DIR/$unit"; then
    [[ -f "$UNIT_DIR/$unit" ]] && run cp "$UNIT_DIR/$unit" "$UNIT_DIR/$unit.bak-$(date +%Y%m%d%H%M%S)"
    run cp "$REPO/deploy/$unit" "$UNIT_DIR/$unit"; CHANGED=1
  fi
  ok "$unit installed"
done
run systemctl --user daemon-reload
run systemctl --user enable synergia-api.service synergia-gateway.service >/dev/null 2>&1
ok "enabled at boot"
if [[ "$(loginctl show-user "$USER" -p Linger --value 2>/dev/null)" == "yes" ]]; then
  ok "lingering enabled (services run without a login session)"
else
  run loginctl enable-linger "$USER" && ok "lingering enabled" || note "run: sudo loginctl enable-linger $USER"
fi

# ------------------------------------------------------------------ 5. firewall
say "Firewall"
FW_STATUS="pending"; FW_APPLIED=""
fw_cmds() { for n in ${NETWORKS//,/ }; do
  echo "sudo ufw allow proto tcp from $n to $IP port $PORT comment synergia-gateway"; done; }
if [[ $FIREWALL -eq 0 ]]; then
  note "skipped (--no-firewall)"; FW_STATUS="skipped"
elif ! command -v ufw >/dev/null 2>&1; then
  note "ufw is not installed; make sure any other firewall allows $PORT/tcp from: $NETWORKS"
  FW_STATUS="absent"
elif [[ $DRY_RUN -eq 1 ]]; then
  fw_cmds | sed 's/^/    would run: /'
elif sudo -n true 2>/dev/null || { [[ -t 0 ]] && echo "    sudo is needed once to add the firewall rules:" && sudo -v; }; then
  if sudo ufw status | head -1 | grep -q "Status: active"; then
    for n in ${NETWORKS//,/ }; do
      out="$(sudo ufw allow proto tcp from "$n" to "$IP" port "$PORT" comment synergia-gateway 2>&1)"
      case "$out" in
        *"Skipping"*) ok "$n -> $IP:$PORT (already allowed)" ;;
        *"added"*|*"updated"*) ok "$n -> $IP:$PORT (rule added)" ;;
        *) die "ufw: $out" ;;
      esac
    done
    FW_STATUS="applied"; FW_APPLIED="$NETWORKS"
  else
    note "ufw is installed but inactive: nothing blocks port $PORT. Rules were not added and ufw was not enabled."
    FW_STATUS="inactive"; FW_APPLIED="$NETWORKS"
  fi
else
  note "sudo is not available non-interactively. Run this script again in a terminal, or ask IT to run:"
  fw_cmds | sed 's/^/          /'
fi

# ------------------------------------------------------------------ 6. apply, verify, record
say "Apply and verify"
if [[ $DRY_RUN -eq 1 ]]; then
  note "dry run: nothing changed"; exit 0
fi
if [[ $CHANGED -eq 1 ]] || ! systemctl --user is-active -q synergia-gateway; then
  systemctl --user restart synergia-gateway synergia-api; sleep 3; ok "gateway and API restarted"
else
  ok "no configuration change; services left running"
fi
systemctl --user is-active -q synergia-gateway || die "synergia-gateway is not running: journalctl --user -u synergia-gateway"
systemctl --user is-active -q synergia-api || die "synergia-api is not running: journalctl --user -u synergia-api"
curl -fsS -m 5 --cacert "$TLS_DIR/gateway.pem" "https://$IP:$PORT/healthz" >/dev/null \
  && ok "https://$IP:$PORT answers with the pinned certificate" \
  || die "https://$IP:$PORT does not answer; see journalctl --user -u synergia-gateway"
for p in 8000 5433 9090 5190 4318; do
  if ss -ltn | awk '{print $4}' | grep -E ":$p\$" | grep -vqE '^(127\.0\.0\.1|\[::1\]):'; then
    die "port $p is listening beyond loopback; it must stay private"
  fi
done
ok "admin API, PostgreSQL, Prometheus, Grafana and collector stay on loopback"

"$PY" - "$STATE" "$NETWORKS" "$FW_STATUS" "$FW_APPLIED" "$IP" "$PORT" "$TLS_DIR/gateway.pem" <<'EOF'
import json, os, subprocess, sys, tempfile, time
path, nets, fw, applied, ip, port, cert = sys.argv[1:]
old = {}
if os.path.exists(path):
    try:
        old = json.load(open(path))
    except ValueError:
        old = {}
now = int(time.time())
prev_fw = old.get("firewall") or {}
if fw in ("applied", "inactive"):
    firewall = {"status": fw, "networks": sorted(set(applied.split(",")) | set(prev_fw.get("networks") or [])),
                "port": int(port), "at": now}
else:  # keep what was applied earlier; record what is still pending
    firewall = dict(prev_fw) if prev_fw.get("status") in ("applied", "inactive") else {"status": fw, "networks": []}
    firewall["pending"] = [n for n in nets.split(",") if n not in (prev_fw.get("networks") or [])]
fp = subprocess.run(["openssl", "x509", "-noout", "-fingerprint", "-sha256", "-in", cert],
                    capture_output=True, text=True).stdout.strip().split("=")[-1]
state = {"provisioned_at": now, "gateway_url": f"https://{ip}:{port}", "networks": nets.split(","),
         "firewall": firewall, "certificate_sha256": fp, "script": "deploy/provision-server.sh"}
fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path))
with os.fdopen(fd, "w") as f:
    json.dump(state, f, indent=2)
os.chmod(tmp, 0o600)
os.replace(tmp, path)
EOF
ok "recorded $STATE"

say "Result"
case "$FW_STATUS" in
  applied|inactive) echo "    Server is ready. Enroll employees from the dashboard (Enrollment); no networking steps per employee." ;;
  *) echo "    Almost ready: the firewall rules above still need to be added once (then re-run this script)." ;;
esac
