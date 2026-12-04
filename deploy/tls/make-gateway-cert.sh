#!/usr/bin/env bash
# Create the Synergia pilot TLS certificate for the ingestion gateway.
#
#   deploy/tls/make-gateway-cert.sh --ip 192.168.70.32 [--dns NAME] [--out DIR] [--days 825] [--force]
#
# Produces in DIR (default ~/.config/synergia/tls, mode 700):
#   gateway.pem   self-signed server certificate (SAN = the IP and optional DNS name)
#   gateway.key   private key (mode 600; never leaves this server)
#
# Employee installers pin gateway.pem: the agent trusts exactly this certificate
# for the Synergia server, and Claude Code trusts it via NODE_EXTRA_CA_CERTS in
# ~/.claude/settings.json. It is CA:FALSE, so it cannot be used to sign other
# certificates: a leaked key could impersonate only the gateway, never another
# site. Certificate verification is never disabled.
#
# This is the pilot path until IT issues an approved certificate (see MONITORING.md).
# Replacing the certificate changes the pin: employees then run the new installer
# or 'repair' with it.
set -euo pipefail
IP=""; DNS=""; OUT="${HOME}/.config/synergia/tls"; DAYS=825; FORCE=0
while [[ $# -gt 0 ]]; do
  case "$1" in
    --ip) IP="$2"; shift 2 ;;
    --dns) DNS="$2"; shift 2 ;;
    --out) OUT="$2"; shift 2 ;;
    --days) DAYS="$2"; shift 2 ;;
    --force) FORCE=1; shift ;;
    *) echo "Unknown argument: $1" >&2; exit 2 ;;
  esac
done
[[ "$IP" =~ ^[0-9]{1,3}(\.[0-9]{1,3}){3}$ ]] || { echo "--ip IPv4 address is required" >&2; exit 2; }
[[ -z "$DNS" || "$DNS" =~ ^[A-Za-z0-9.-]+$ ]] || { echo "invalid --dns" >&2; exit 2; }
[[ "$DAYS" =~ ^[0-9]+$ ]] || { echo "invalid --days" >&2; exit 2; }
umask 077
mkdir -p "$OUT"; chmod 700 "$OUT"; cd "$OUT"
if [[ -f gateway.pem && $FORCE -eq 0 ]]; then
  echo "gateway.pem already exists in $OUT; use --force to replace it (this changes the employee pin)." >&2
  exit 1
fi
SAN="IP:${IP}${DNS:+,DNS:${DNS}}"
openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes -sha256 -days "$DAYS" \
  -keyout gateway.key.new -out gateway.pem.new -subj "/O=INGSOL/OU=Synergia ingestion gateway" \
  -addext "subjectAltName=${SAN}" \
  -addext "basicConstraints=critical,CA:FALSE" \
  -addext "keyUsage=critical,digitalSignature" \
  -addext "extendedKeyUsage=serverAuth" 2>/dev/null
mv gateway.key.new gateway.key; mv gateway.pem.new gateway.pem
chmod 600 gateway.key; chmod 644 gateway.pem
echo "Certificate for ${SAN}, expires $(openssl x509 -enddate -noout -in gateway.pem | cut -d= -f2)"
echo "SHA-256 fingerprint: $(openssl x509 -fingerprint -sha256 -noout -in gateway.pem | cut -d= -f2)"
