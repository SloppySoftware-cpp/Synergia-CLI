#!/usr/bin/env bash
# Synergia CLI employee installer for Linux and macOS.
#
# Employees normally receive a personalised copy (synergia-setup.sh) and run:
#   bash ~/Downloads/synergia-setup.sh
# After installation a copy without the one-time token is kept in the agent
# folder (bin/synergia-install.sh) for status / repair / uninstall.
#
#   bash synergia-install.sh install   --server URL   # enroll this computer (token: SYNERGIA_ENROLL_TOKEN or prompt)
#   bash synergia-install.sh status                    # local + server status, scheduler state
#   bash synergia-install.sh repair                    # reinstall agent, settings and scheduler; send a report
#   bash synergia-install.sh disable                   # stop reporting and remove telemetry settings (keeps enrollment)
#   bash synergia-install.sh enable                    # same as repair
#   bash synergia-install.sh uninstall                 # disable, revoke this computer's server access, delete agent data
#
# Options: --server URL  --ca-file PATH  --accept-disclosure  --agent PATH  --no-telemetry-check
#
# Safe to run again (idempotent). Runs as the signed-in user; never needs sudo.
# Never collects Claude passwords, OAuth tokens, cookies, prompts, responses or SSH passwords.
set -euo pipefail

SYNERGIA_SERVER_DEFAULT="__SYNERGIA_SERVER__"
SYNERGIA_TOKEN_DEFAULT="__SYNERGIA_TOKEN__"
SYNERGIA_AGENT_SHA256="__SYNERGIA_AGENT_SHA256__"
SYNERGIA_AGENT_B64="__SYNERGIA_AGENT_B64__"
SYNERGIA_TRUST_B64="__SYNERGIA_TRUST_B64__"
SYNERGIA_NETWORKS="__SYNERGIA_NETWORKS__"

ACTION="install"
SERVER="${SYNERGIA_SERVER:-}"
CA_FILE=""
ACCEPT=()
AGENT_SRC=""
TELEMETRY_CHECK=1

while [[ $# -gt 0 ]]; do
  case "$1" in
    install|status|repair|disable|enable|uninstall) ACTION="$1"; shift ;;
    --server) SERVER="$2"; shift 2 ;;
    --ca-file) CA_FILE="$2"; shift 2 ;;
    --accept-disclosure) ACCEPT=(--accept-disclosure); shift ;;
    --agent) AGENT_SRC="$2"; shift 2 ;;
    --no-telemetry-check) TELEMETRY_CHECK=0; shift ;;
    -h|--help) sed -n '2,15p' "$0"; exit 0 ;;
    *) echo "Unknown argument: $1" >&2; exit 2 ;;
  esac
done

say()  { printf '\n==> %s\n' "$*"; }
ok()   { printf '    OK  %s\n' "$*"; }
die()  { printf '\nERROR: %s\n' "$*" >&2; printf '\nSetup did not finish. Fix the problem above and run the same file again.\n' >&2; exit 1; }

[[ "$SYNERGIA_SERVER_DEFAULT" == __SYNERGIA* ]] && SYNERGIA_SERVER_DEFAULT=""
[[ "$SYNERGIA_TOKEN_DEFAULT" == __SYNERGIA* ]] && SYNERGIA_TOKEN_DEFAULT=""
[[ "$SYNERGIA_AGENT_SHA256" == __SYNERGIA* ]] && SYNERGIA_AGENT_SHA256=""
[[ "$SYNERGIA_AGENT_B64" == __SYNERGIA* ]] && SYNERGIA_AGENT_B64=""
[[ "$SYNERGIA_TRUST_B64" == __SYNERGIA* ]] && SYNERGIA_TRUST_B64=""
[[ "$SYNERGIA_NETWORKS" == __SYNERGIA* ]] && SYNERGIA_NETWORKS=""
SERVER="${SERVER:-$SYNERGIA_SERVER_DEFAULT}"
SERVER="${SERVER%/}"
export SYNERGIA_ENROLL_TOKEN="${SYNERGIA_ENROLL_TOKEN:-$SYNERGIA_TOKEN_DEFAULT}"

[[ $EUID -eq 0 ]] && die "Run as your normal user, not root: the agent must use YOUR Claude Code login."

OS="$(uname -s)"
case "$OS" in
  Linux)  BASE="${SYNERGIA_AGENT_HOME:-${XDG_CONFIG_HOME:-$HOME/.config}/synergia-agent}" ;;
  Darwin) BASE="${SYNERGIA_AGENT_HOME:-$HOME/Library/Application Support/Synergia}" ;;
  *) die "Unsupported OS $OS. Use install.ps1 on Windows." ;;
esac
export SYNERGIA_AGENT_HOME="$BASE"
AGENT="$BASE/bin/synergia-quota-agent.py"
SCHEDULER="${SYNERGIA_SCHEDULER:-auto}"   # auto | none (tests)
UNIT_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
PLIST="$HOME/Library/LaunchAgents/in.ingsol.synergia-agent.plist"

find_claude() {
  local c
  for c in "$(command -v claude 2>/dev/null || true)" "$HOME/.local/bin/claude" "$HOME/.claude/local/claude" \
           /opt/homebrew/bin/claude /usr/local/bin/claude; do
    [[ -n "$c" && -x "$c" ]] && { echo "$c"; return 0; }
  done
  return 1
}

find_python() {
  local p
  for p in "$(command -v python3 2>/dev/null || true)" /usr/bin/python3 /opt/homebrew/bin/python3 /usr/local/bin/python3; do
    [[ -n "$p" && -x "$p" ]] && "$p" -c 'import sys; sys.exit(sys.version_info < (3, 9))' 2>/dev/null && { echo "$p"; return 0; }
  done
  return 1
}

check_prereqs() {
  say "Checking prerequisites"
  CLAUDE="$(find_claude)" || die "Claude Code is not installed for this user. Install it, sign in with your work account, then rerun."
  ok "Claude Code: $CLAUDE"
  PY="$(find_python)" || die "Python 3.9+ is required (python3). Install it, then rerun."
  ok "Python: $PY ($("$PY" -c 'import platform; print(platform.python_version())'))"
}

agent() { "$PY" "$AGENT" "$@" --claude "$CLAUDE"; }

b64_to_file() {  # base64 text in $1 -> file $2 (portable: uses the Python already found)
  printf '%s' "$1" | "$PY" -c 'import base64,sys; sys.stdout.buffer.write(base64.b64decode(sys.stdin.read()))' > "$2"
}

use_embedded_trust() {
  # Pinned certificate of the Synergia gateway (HTTPS). Verification stays on.
  [[ -z "$CA_FILE" && -n "$SYNERGIA_TRUST_B64" ]] || return 0
  mkdir -p "$BASE"; chmod 700 "$BASE"
  CA_FILE="$BASE/server-trust-install.pem"
  b64_to_file "$SYNERGIA_TRUST_B64" "$CA_FILE"
}

save_installer() {
  # Keep a copy without the one-time token for status / repair / uninstall.
  local self="${BASH_SOURCE[0]}" dest="$BASE/bin/synergia-install.sh"
  [[ -f "$self" ]] || return 0
  [[ "$(cd "$(dirname "$self")" && pwd)/$(basename "$self")" == "$dest" ]] && return 0
  sed 's/^SYNERGIA_TOKEN_DEFAULT=.*/SYNERGIA_TOKEN_DEFAULT=""/' "$self" > "$dest.tmp" && chmod 700 "$dest.tmp" && mv "$dest.tmp" "$dest"
  ok "Saved installer: $dest"
}

sha256_of() {
  if command -v sha256sum >/dev/null 2>&1; then sha256sum "$1" | cut -d' ' -f1
  else shasum -a 256 "$1" | cut -d' ' -f1; fi
}

install_agent() {
  say "Installing the Synergia agent"
  mkdir -p "$BASE/bin"; chmod 700 "$BASE"
  local src="$AGENT_SRC" tmp=""
  if [[ -z "$src" && -n "$SYNERGIA_AGENT_B64" ]]; then
    tmp="$(mktemp)"; b64_to_file "$SYNERGIA_AGENT_B64" "$tmp"; src="$tmp"
  fi
  if [[ -z "$src" ]]; then
    local here; here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
    [[ -f "$here/synergia-quota-agent.py" ]] && src="$here/synergia-quota-agent.py"
  fi
  if [[ -z "$src" ]]; then
    [[ -n "$SERVER" ]] || die "No --server given and no local agent file found."
    tmp="$(mktemp)"
    curl -fsSL ${CA_FILE:+--cacert "$CA_FILE"} "$SERVER/ingest/v1/agent.py" -o "$tmp" || die "Could not download the agent from $SERVER (tunnel or network down?)."
    src="$tmp"
  fi
  if [[ -n "$SYNERGIA_AGENT_SHA256" ]]; then
    [[ "$(sha256_of "$src")" == "$SYNERGIA_AGENT_SHA256" ]] || die "Agent checksum mismatch; refusing to install."
    ok "Agent checksum verified"
  fi
  install -m 700 "$src" "$AGENT"
  if [[ -n "$tmp" ]]; then rm -f "$tmp"; fi
  ok "Agent: $AGENT"
}

install_scheduler() {
  [[ "$SCHEDULER" == "none" ]] && { ok "Scheduler skipped (SYNERGIA_SCHEDULER=none)"; return; }
  say "Scheduling a quota report every 15 minutes"
  local path_env; path_env="$(dirname "$CLAUDE"):/usr/local/bin:/usr/bin:/bin"
  if [[ "$OS" == "Linux" ]]; then
    command -v systemctl >/dev/null 2>&1 && systemctl --user show-environment >/dev/null 2>&1 \
      || die "systemd user services are not available. Add a cron entry instead: */15 * * * * \"$PY\" \"$AGENT\" report --quiet"
    mkdir -p "$UNIT_DIR"
    cat > "$UNIT_DIR/synergia-agent.service" <<EOF
[Unit]
Description=Synergia agent: report Claude subscription limits for this user

[Service]
Type=oneshot
Environment="PATH=$path_env"
Environment="SYNERGIA_AGENT_HOME=$BASE"
ExecStart="$PY" "$AGENT" report --quiet --claude "$CLAUDE"
TimeoutStartSec=180
Nice=10
EOF
    cat > "$UNIT_DIR/synergia-agent.timer" <<'EOF'
[Unit]
Description=Run the Synergia agent every 15 minutes

[Timer]
OnBootSec=3min
OnUnitActiveSec=15min
RandomizedDelaySec=60
Persistent=true

[Install]
WantedBy=timers.target
EOF
    systemctl --user daemon-reload
    systemctl --user enable --now synergia-agent.timer >/dev/null
    ok "systemd user timer: synergia-agent.timer"
  else
    mkdir -p "$HOME/Library/LaunchAgents"
    "$PY" - "$PLIST" "$PY" "$AGENT" "$CLAUDE" "$BASE" "$path_env" <<'EOF'
import plistlib, sys
plist, py, agent, claude, base, path = sys.argv[1:]
with open(plist, "wb") as f:
    plistlib.dump({
        "Label": "in.ingsol.synergia-agent",
        "ProgramArguments": [py, agent, "report", "--quiet", "--claude", claude],
        "StartInterval": 900, "RunAtLoad": True, "ProcessType": "Background",
        "EnvironmentVariables": {"PATH": path, "SYNERGIA_AGENT_HOME": base},
        "StandardOutPath": base + "/agent.log", "StandardErrorPath": base + "/agent.log",
    }, f)
EOF
    launchctl bootout "gui/$(id -u)" "$PLIST" >/dev/null 2>&1 || true
    launchctl bootstrap "gui/$(id -u)" "$PLIST"
    ok "launchd agent: in.ingsol.synergia-agent"
  fi
}

remove_scheduler() {
  [[ "$SCHEDULER" == "none" ]] && return
  if [[ "$OS" == "Linux" ]]; then
    systemctl --user disable --now synergia-agent.timer >/dev/null 2>&1 || true
    rm -f "$UNIT_DIR/synergia-agent.timer" "$UNIT_DIR/synergia-agent.service"
    systemctl --user daemon-reload >/dev/null 2>&1 || true
  else
    launchctl bootout "gui/$(id -u)" "$PLIST" >/dev/null 2>&1 || true
    rm -f "$PLIST"
  fi
  ok "Scheduler removed"
}

scheduler_state() {
  [[ "$SCHEDULER" == "none" ]] && { echo "skipped"; return; }
  if [[ "$OS" == "Linux" ]]; then
    systemctl --user is-active synergia-agent.timer 2>/dev/null || true
  else
    launchctl print "gui/$(id -u)/in.ingsol.synergia-agent" >/dev/null 2>&1 && echo "loaded" || echo "not loaded"
  fi
}

case "$ACTION" in
  install)
    check_prereqs
    install_agent
    use_embedded_trust
    if [[ -z "$SERVER" ]]; then
      SERVER="$("$PY" -c 'import json,sys; print(json.load(open(sys.argv[1])).get("server",""))' "$BASE/config.json" 2>/dev/null || true)"
    fi
    [[ -n "$SERVER" ]] || die "Pass --server URL (from your enrollment invitation)."
    say "Checking your Claude account and the connection to Synergia"
    agent preflight --server "$SERVER" ${CA_FILE:+--ca-file "$CA_FILE"} --networks "$SYNERGIA_NETWORKS" \
      || die "The checks above failed; nothing was changed."
    say "Monitoring authorization"
    agent enroll --server "$SERVER" ${CA_FILE:+--ca-file "$CA_FILE"} ${ACCEPT[@]+"${ACCEPT[@]}"}
    say "Configuring Claude Code telemetry (metrics only)"
    agent configure-otel
    say "Sending the first quota report"
    agent report
    TELEMETRY_OK="skipped"
    if [[ $TELEMETRY_CHECK -eq 1 ]]; then
      say "Checking that telemetry reaches the server (one zero-token Claude Code session)"
      if agent verify-telemetry --wait 90; then TELEMETRY_OK="confirmed"
      else TELEMETRY_OK="not confirmed yet (it starts after Claude Code restarts)"; fi
    fi
    install_scheduler
    save_installer
    if [[ "$CA_FILE" == "$BASE/server-trust-install.pem" ]]; then rm -f "$CA_FILE"; fi
    say "Installation complete"
    echo "    OK  Connected securely to $SERVER"
    echo "    OK  Monitoring authorized and this computer enrolled"
    echo "    OK  First subscription-limits report sent"
    echo "    --  Usage telemetry: $TELEMETRY_OK"
    echo "    OK  Reports every 15 minutes in the background"
    echo "    Restart any open Claude Code sessions to start sending telemetry."
    echo "    Status: bash \"$BASE/bin/synergia-install.sh\" status    Remove: bash \"$BASE/bin/synergia-install.sh\" uninstall"
    ;;
  status)
    check_prereqs
    [[ -f "$AGENT" ]] || die "Not installed."
    agent status || true
    echo "scheduler                $(scheduler_state)"
    ;;
  repair|enable)
    check_prereqs
    [[ -f "$BASE/config.json" ]] || die "Not enrolled yet. Run: bash $0 install --server URL"
    install_agent
    agent configure-otel
    agent report
    install_scheduler
    save_installer
    say "Repair complete"
    ;;
  disable)
    check_prereqs
    remove_scheduler
    [[ -f "$AGENT" ]] && agent unconfigure-otel
    say "Monitoring disabled on this computer (enrollment kept; run 'enable' to resume)"
    ;;
  uninstall)
    check_prereqs
    remove_scheduler
    [[ -f "$AGENT" ]] && agent uninstall
    rm -rf "$BASE/bin"
    rmdir "$BASE" 2>/dev/null || true
    say "Uninstalled"
    ;;
esac
