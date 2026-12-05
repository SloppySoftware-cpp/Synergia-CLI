#!/usr/bin/env python3
"""Synergia CLI quota agent: report a user's ACTUAL Claude subscription limits.

Runs on the employee's own machine, under the employee's own Claude Code login,
with their consent. It uses only documented Claude Code interfaces:

  * `claude -p "/usage" --output-format stream-json`  -> usage_report.rate_limits
    (documented in the Agent SDK reference; marked experimental there)
  * `claude auth status --json`                         -> email, org, plan

It never reads credential files, cookies, or tokens, and never calls Anthropic
endpoints itself. Only whitelisted fields leave the machine: limit kind,
percent used, reset time, severity, plus email/org/plan for attribution.

The probe runs with telemetry forced off, so it does not add sessions to the
OpenTelemetry consumption data, and with session persistence off, so it leaves
no transcripts.

Enrolled use (installed by install.sh / install.ps1):
  synergia-quota-agent.py enroll --server URL   # token from SYNERGIA_ENROLL_TOKEN or a prompt
  synergia-quota-agent.py report                # send one quota observation (scheduler runs this)
  synergia-quota-agent.py configure-otel        # merge OTel settings into ~/.claude/settings.json
  synergia-quota-agent.py unconfigure-otel      # restore the settings this agent changed
  synergia-quota-agent.py verify-telemetry      # zero-token check that metrics reach the server
  synergia-quota-agent.py otel-headers          # used by Claude Code's otelHeadersHelper
  synergia-quota-agent.py status | rotate | uninstall

Legacy use (unchanged):
  synergia-quota-agent.py                 # print the sanitized observation (dry run)
  synergia-quota-agent.py --push URL      # POST to the Synergia API (key from env)
  synergia-quota-agent.py --write PATH    # write the observation to a local file

Secrets are never taken from the command line (process listings are visible
to other users): the legacy reporter key comes from SYNERGIA_REPORTER_KEY, the
enrollment token from SYNERGIA_ENROLL_TOKEN or a hidden prompt, and the
reporter credential is stored in a file readable only by this user.
"""
import argparse
import datetime as dt
import getpass
import json
import os
import platform
import re
import shutil
import socket
import ssl
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request

SCHEMA = 1
AGENT_VERSION = "2.2.0"
DISCLOSURE_VERSION = "2026-12-04"
_KIND = re.compile(r"^[a-z0-9_.:-]{1,40}$")
# Force telemetry off for the probe so it never inflates OTel session counts.
_PROBE_SETTINGS = json.dumps({"env": {
    "CLAUDE_CODE_ENABLE_TELEMETRY": "0",
    "OTEL_METRICS_EXPORTER": "none",
    "OTEL_LOGS_EXPORTER": "none",
}})


class AgentError(RuntimeError):
    pass


class NetworkError(AgentError):
    """The server could not be reached (safe to retry)."""


class TlsError(AgentError):
    """The server did not present the expected certificate (never retried)."""


def _run(cmd, timeout):
    try:
        proc = subprocess.run(
            cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True,
            encoding="utf-8", errors="replace",
            timeout=timeout, cwd=os.path.expanduser("~"),
        )
    except FileNotFoundError:
        raise AgentError("Claude Code CLI not found; pass --claude PATH.")
    except subprocess.TimeoutExpired:
        raise AgentError(f"'{' '.join(cmd[:3])}' timed out after {timeout}s.")
    if proc.returncode != 0:
        raise AgentError(f"'{' '.join(cmd[:3])}' exited with {proc.returncode}.")
    return proc.stdout


def _epoch(value):
    """ISO-8601 or epoch -> int epoch seconds, or None."""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return int(value)
    if isinstance(value, str):
        try:
            parsed = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=dt.timezone.utc)
        return int(parsed.timestamp())
    return None


def read_identity(claude, timeout):
    raw = _run([claude, "auth", "status", "--json"], timeout)
    try:
        status = json.loads(raw)
    except ValueError:
        raise AgentError("Unexpected output from 'claude auth status --json'.")
    if not status.get("loggedIn"):
        raise AgentError("Claude Code is not signed in for this user.")
    if status.get("authMethod") != "claude.ai":
        raise AgentError("Not signed in with a claude.ai subscription; no plan limits apply.")
    email = status.get("email")
    if not isinstance(email, str) or "@" not in email:
        raise AgentError("Signed-in account has no email to attribute the observation to.")
    # Whitelist: nothing else from auth status is kept.
    return {
        "email": email.strip().lower(),
        "org_id": str(status.get("orgId") or ""),
        "org_name": str(status.get("orgName") or ""),
        "subscription_type": str(status.get("subscriptionType") or ""),
    }


def read_limits(claude, timeout):
    raw = _run([
        claude, "-p", "/usage", "--no-session-persistence",
        "--settings", _PROBE_SETTINGS,
        "--output-format", "stream-json", "--verbose",
    ], timeout)
    report = None
    for line in raw.splitlines():
        try:
            msg = json.loads(line)
        except ValueError:
            continue
        rl = (msg.get("usage_report") or {}).get("rate_limits") if isinstance(msg, dict) else None
        if isinstance(rl, dict):
            report = rl
    if report is None:
        raise AgentError(
            "Claude Code returned no usage_report.rate_limits (plan not supported, "
            "not signed in with claude.ai, or the experimental interface changed)."
        )
    limits = []
    for item in report.get("limits") or []:
        if not isinstance(item, dict):
            continue
        kind, pct = item.get("kind"), item.get("percent")
        reset = _epoch(item.get("resets_at"))
        if not (isinstance(kind, str) and _KIND.match(kind)):
            continue
        if isinstance(pct, bool) or not isinstance(pct, (int, float)) or not 0 <= pct <= 100:
            continue
        group = item.get("group")
        sev = item.get("severity")
        scope = item.get("scope")
        limits.append({
            "kind": kind,
            "group": group if isinstance(group, str) and _KIND.match(group) else None,
            "percent": float(pct),
            "resets_at": reset,
            "severity": sev if isinstance(sev, str) and _KIND.match(sev) else None,
            "is_active": bool(item.get("is_active")),
            "scope": scope if isinstance(scope, str) and _KIND.match(scope) else None,
        })
    extra = report.get("extra_usage") if isinstance(report.get("extra_usage"), dict) else {}
    util = extra.get("utilization")
    return limits, {
        "is_enabled": bool(extra.get("is_enabled")),
        "utilization": float(util) if isinstance(util, (int, float)) and not isinstance(util, bool) else None,
    }


def observe(claude, timeout):
    identity = read_identity(claude, timeout)
    limits, extra = read_limits(claude, timeout)
    return {
        "schema": SCHEMA,
        "source": "claude_code_usage_report",
        "observed_at": int(time.time()),
        "subject": identity,
        "limits": limits,
        "extra_usage": extra,
    }


def push(observation, url, key, timeout):
    body = json.dumps(observation).encode()
    req = urllib.request.Request(
        url.rstrip("/") + "/api/quota/observations", data=body, method="POST",
        headers={"Content-Type": "application/json", "X-API-Key": key,
                 "User-Agent": "synergia-quota-agent/1"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode(errors="replace")[:200]
        raise AgentError(f"API rejected the observation: HTTP {exc.code} {detail}")
    except urllib.error.URLError as exc:
        raise AgentError(f"API unreachable: {exc.reason}")


def write_file(observation, path):
    path = os.path.expanduser(path)
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path) or ".")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(observation, f)
    os.replace(tmp, path)


# ============================================================ enrolled mode
DISCLOSURE = """
SYNERGIA CLAUDE CODE USAGE MONITORING: DISCLOSURE ({version})

Your employer (INGSOL) monitors Claude Code subscription usage so administrators
can plan capacity. If you authorize it, this computer will send to the
Synergia server, for YOUR OWN signed-in Claude account only:

  * Subscription limits from Claude Code's /usage report: five-hour and weekly
    percent used, reset times, severity. Checked about every 15 minutes.
  * Claude Code OpenTelemetry METRICS: token counts, estimated cost, session
    counts, active time, model names, your Claude account and organization IDs.
  * Your work email, organization name, plan type, hostname and OS, to match
    the reports to your enrollment.

It does NOT collect: prompts, responses, code, file contents, tool inputs,
Claude passwords, OAuth tokens, browser cookies or SSH passwords. Prompt and
event logging stay disabled.

Who can see it: Synergia administrators and authorized viewers. Data is kept
for the configured retention period (default 90 days for quota history).
You can stop monitoring at any time with the installer's "uninstall" command,
which also revokes this computer's access on the server.
"""


class Paths:
    def __init__(self):
        system = platform.system()
        if system == "Windows":
            base = os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), "Synergia")
        elif system == "Darwin":
            base = os.path.expanduser("~/Library/Application Support/Synergia")
        else:
            base = os.path.join(os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"),
                                "synergia-agent")
        self.base = os.environ.get("SYNERGIA_AGENT_HOME") or base
        self.config = os.path.join(self.base, "config.json")
        self.credential = os.path.join(self.base, "credential")
        claude_dir = os.environ.get("CLAUDE_CONFIG_DIR") or os.path.expanduser("~/.claude")
        self.settings = os.path.join(claude_dir, "settings.json")


def _restrict(path):
    """Make a file readable and writable by the current user only."""
    if os.name == "nt":
        user = os.environ.get("USERNAME", "")
        if user:
            subprocess.run(["icacls", path, "/inheritance:r", "/grant:r", f"{user}:F"],
                           capture_output=True, check=False)
    else:
        os.chmod(path, 0o600)


def _atomic_write(path, text, private=False):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if private and os.name != "nt":
        os.chmod(os.path.dirname(path), 0o700)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), prefix=".tmp-")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(text)
    if private:
        _restrict(tmp)
    os.replace(tmp, path)
    if private:
        _restrict(path)


def load_config(paths):
    try:
        with open(paths.config, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save_config(paths, cfg):
    _atomic_write(paths.config, json.dumps(cfg, indent=2), private=True)


def load_credential(paths):
    try:
        with open(paths.credential, encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return ""


def _check_server(url):
    url = url.rstrip("/")
    if not url.startswith(("https://", "http://127.0.0.1", "http://localhost", "http://[::1]")):
        raise AgentError("Refusing plaintext HTTP to a non-loopback server; use https:// "
                         "(or the SSH tunnel, which is http://127.0.0.1:PORT).")
    return url


def http(method, url, body=None, token=None, ca_file=None, timeout=30):
    data = json.dumps(body).encode() if body is not None else None
    headers = {"User-Agent": f"synergia-agent/{AGENT_VERSION}", "Accept": "application/json"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    if token:
        headers["Authorization"] = f"Bearer {token}"
    ctx = ssl.create_default_context(cafile=ca_file) if (url.startswith("https://") and ca_file) else None
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
            raw = resp.read()
            return resp.status, (json.loads(raw) if raw else {})
    except urllib.error.HTTPError as exc:
        try:
            detail = json.loads(exc.read() or b"{}").get("detail", "")
        except ValueError:
            detail = ""
        return exc.code, {"detail": detail or exc.reason}
    except urllib.error.URLError as exc:
        base = url.split("/ingest")[0]
        if isinstance(exc.reason, ssl.SSLCertVerificationError) or "CERTIFICATE_VERIFY_FAILED" in str(exc.reason):
            raise TlsError(f"Security check failed: {base} did not present the Synergia server certificate. "
                           "Do not continue; tell your Synergia administrator.")
        raise NetworkError(f"Could not reach the Synergia server at {base} ({exc.reason}).")
    except (TimeoutError, ConnectionError, OSError) as exc:  # socket timeouts during read
        raise NetworkError(f"Could not reach the Synergia server at {url.split('/ingest')[0]} ({exc}).")


RETRY_DELAYS = (5, 15)


def http_retry(method, url, body=None, token=None, ca_file=None, timeout=30, delays=RETRY_DELAYS, quiet=False):
    """http() with retries for network failures and busy servers. TLS failures are never retried."""
    for attempt in range(len(delays) + 1):
        try:
            code, resp = http(method, url, body, token=token, ca_file=ca_file, timeout=timeout)
            if code not in (429, 502, 503, 504) or attempt == len(delays):
                return code, resp
            reason = f"server busy (HTTP {code})"
        except NetworkError as exc:
            if attempt == len(delays):
                raise
            reason = str(exc)
        if not quiet:
            print(f"  {reason} Retrying in {delays[attempt]} s...")
        time.sleep(delays[attempt])
    raise NetworkError("unreachable")  # not reached


def _local_ip_for(server):
    """The local address this computer uses to reach the server (no packets sent)."""
    host = urllib.parse.urlsplit(server).hostname or ""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect((host, 443))
            return s.getsockname()[0]
    except OSError:
        return None


def _network_hint(server, networks):
    import ipaddress
    ip = _local_ip_for(server)
    nets = [n.strip() for n in (networks or "").split(",") if n.strip()]
    lines = ["", "", "What to do:"]
    inside = None
    if ip and nets:
        try:
            inside = any(ipaddress.ip_address(ip) in ipaddress.ip_network(n, strict=False) for n in nets)
        except ValueError:
            inside = None
    if ip:
        lines.append(f"  * This computer's address is {ip}"
                     + ("" if inside is None else " (an office network address)." if inside
                        else " (not an office network address)."))
    if nets:
        lines.append(f"  * Synergia accepts computers on the office networks: {', '.join(nets)}.")
    if inside is False:
        lines.append("  * Connect to the office network (cable or office Wi-Fi), then run the setup again.")
    else:
        lines.append("  * Check you are at the office and connected, then run the setup again in a few minutes.")
        lines.append("  * If it keeps failing, send this message to your Synergia administrator.")
    lines.append("Nothing was changed on this computer and your setup file can be used again.")
    return "\n".join(lines)


def cmd_preflight(args, paths):
    """Before the disclosure: Claude Code signed in, server reachable over verified HTTPS, invitation valid."""
    server = _check_server(args.server)
    ident = read_identity(args.claude, args.timeout)
    print(f"  OK  Claude Code is signed in as {ident['email']} (plan: {ident['subscription_type'] or 'unknown'})")
    cfg = load_config(paths)
    token = os.environ.get("SYNERGIA_ENROLL_TOKEN", "").strip()
    if cfg.get("server") and load_credential(paths):
        token = ""  # already enrolled: only check the connection
    body = {"token": token, "email": ident["email"] if token else "",
            "host": {"hostname": socket.gethostname().split(".")[0][:63],
                                     "os": {"Windows": "windows", "Darwin": "macos"}.get(platform.system(), "linux")}}
    try:
        code, resp = http_retry("POST", server + "/ingest/v1/preflight", body, ca_file=args.ca_file, timeout=15)
    except TlsError:
        raise
    except NetworkError as exc:
        raise AgentError(str(exc) + _network_hint(server, args.networks))
    if code == 403 and "network" in str(resp.get("detail", "")).lower():
        raise AgentError(str(resp.get("detail")) + _network_hint(server, args.networks))
    if code in (401, 403, 410):
        raise AgentError(str(resp.get("detail") or "The invitation in this setup file is not valid."))
    if code != 200:
        raise AgentError(f"The Synergia server answered HTTP {code}: {resp.get('detail', '')}")
    print(f"  OK  Connected securely to the Synergia server ({server})")
    if resp.get("employee"):
        state = "valid" if resp.get("invitation") == "valid" else "resuming an interrupted setup"
        print(f"  OK  Invitation for {resp['employee']} ({state})")
    return 0



def cmd_enroll(args, paths):
    server = _check_server(args.server)
    token = os.environ.get("SYNERGIA_ENROLL_TOKEN", "").strip()
    cfg = load_config(paths)
    if cfg.get("server") and load_credential(paths):
        # Already enrolled with a working credential (e.g. the setup file was run twice):
        # keep it, whatever token was supplied. A revoked credential falls through to enrollment.
        try:
            code, st = http("GET", cfg["server"] + "/ingest/v1/status", token=load_credential(paths),
                            ca_file=cfg.get("ca_file"))
        except AgentError:
            code, st = 0, {}
        if code == 200:
            print(f"Already enrolled as {st.get('full_name')} (status {st.get('status')}); nothing to do.")
            return 0
    if not token:
        if not sys.stdin.isatty():
            raise AgentError("No enrollment token: set SYNERGIA_ENROLL_TOKEN or run interactively.")
        token = getpass.getpass("Enrollment token (input hidden): ").strip()
    ident = read_identity(args.claude, args.timeout)
    print(f"Claude Code is signed in as {ident['email']} "
          f"(organization: {ident['org_name'] or 'unknown'}, plan: {ident['subscription_type'] or 'unknown'}).")
    print(DISCLOSURE.format(version=DISCLOSURE_VERSION))
    if args.yes:
        print("Authorization given with --accept-disclosure.")
    else:
        if not sys.stdin.isatty():
            raise AgentError("Cannot ask for authorization without a terminal; nothing was enrolled.")
        answer = input("Type YES to authorize monitoring of this account, anything else to cancel: ")
        if answer.strip() != "YES":
            print("Cancelled. Nothing was enrolled or changed.")
            return 3
    body = {
        "token": token,
        "identity": ident,
        "host": {"hostname": socket.gethostname().split(".")[0][:63],
                 "os": {"Windows": "windows", "Darwin": "macos"}.get(platform.system(), "linux")},
        "consent": {"granted": True, "disclosure_version": DISCLOSURE_VERSION},
        "agent_version": AGENT_VERSION,
    }
    code, resp = http_retry("POST", server + "/ingest/v1/enroll", body, ca_file=args.ca_file)
    if code != 200:
        raise AgentError(f"Enrollment refused (HTTP {code}): {resp.get('detail')}")
    _atomic_write(paths.credential, resp["credential"], private=True)
    ca_file = None
    if args.ca_file:
        # Keep the pinned server certificate with the agent, independent of the installer's temp files.
        ca_file = os.path.join(paths.base, "server-trust.pem")
        with open(args.ca_file, encoding="ascii") as f:
            _atomic_write(ca_file, f.read())
    cfg.update({
        "server": server, "ca_file": ca_file,
        "employee_id": resp["employee"]["id"], "full_name": resp["employee"]["full_name"],
        "email": resp["employee"]["email"], "enrolled_at": int(time.time()),
        "credential_expires_at": resp["credential_expires_at"],
        "disclosure_version": DISCLOSURE_VERSION, "agent_version": AGENT_VERSION,
    })
    save_config(paths, cfg)
    print(f"Enrolled as {resp['employee']['full_name']}. Credential stored in {paths.credential} "
          "(readable only by you).")
    return 0


def _require_enrolled(paths):
    cfg, cred = load_config(paths), load_credential(paths)
    if not (cfg.get("server") and cred):
        raise AgentError("This computer is not enrolled. Run the installer with your enrollment token.")
    return cfg, cred


def _maybe_rotate(paths, cfg, cred):
    exp = cfg.get("credential_expires_at") or 0
    if exp and exp - time.time() < 30 * 86400:
        code, resp = http("POST", cfg["server"] + "/ingest/v1/rotate", token=cred, ca_file=cfg.get("ca_file"))
        if code == 200:
            _atomic_write(paths.credential, resp["credential"], private=True)
            cfg["credential_expires_at"] = resp["credential_expires_at"]
            save_config(paths, cfg)
            return resp["credential"]
    return cred


def cmd_report(args, paths):
    cfg, cred = _require_enrolled(paths)
    cred = _maybe_rotate(paths, cfg, cred)
    obs = observe(args.claude, args.timeout)
    if cfg.get("email") and obs["subject"]["email"] != cfg["email"]:
        raise AgentError(f"Claude Code is now signed in as {obs['subject']['email']}, not the enrolled "
                         f"account. Nothing was sent.")
    code, resp = http_retry("POST", cfg["server"] + "/ingest/v1/quota", obs, token=cred, ca_file=cfg.get("ca_file"),
                            delays=(5,), quiet=getattr(args, "quiet", False))
    if code not in (200, 201):
        raise AgentError(f"Server rejected the report (HTTP {code}): {resp.get('detail')}")
    cfg["last_report_at"] = obs["observed_at"]
    save_config(paths, cfg)
    if not args.quiet:
        summary = ", ".join(f"{l['kind']} {l['percent']:g}%" for l in obs["limits"]) or "no limits reported"
        print(f"Synergia: quota report sent ({summary}).")
    return 0


def cmd_otel_headers(args, paths):
    """Print headers for Claude Code's otelHeadersHelper. Never fails loudly."""
    cred = load_credential(paths)
    print(json.dumps({"Authorization": f"Bearer {cred}"} if cred else {}))
    return 0


def _managed_settings(cfg):
    exe, script = sys.executable, os.path.abspath(__file__)
    if os.name == "nt":  # forward slashes work in both cmd and Git Bash
        exe, script = exe.replace("\\", "/"), script.replace("\\", "/")
    helper = f'"{exe}" "{script}" otel-headers'
    env = {
        "CLAUDE_CODE_ENABLE_TELEMETRY": "1",
        "OTEL_METRICS_EXPORTER": "otlp",
        "OTEL_EXPORTER_OTLP_METRICS_PROTOCOL": "http/json",
        "OTEL_EXPORTER_OTLP_METRICS_ENDPOINT": cfg["server"] + "/ingest/v1/metrics",
        "OTEL_EXPORTER_OTLP_METRICS_TEMPORALITY_PREFERENCE": "cumulative",
        "OTEL_METRICS_INCLUDE_ACCOUNT_UUID": "true",
        "OTEL_LOGS_EXPORTER": "none",
        "OTEL_LOG_USER_PROMPTS": "0",
        "OTEL_LOG_TOOL_DETAILS": "0",
    }
    if cfg.get("ca_file") and cfg.get("claude_ca_bundle"):
        # Claude Code trusts the pinned Synergia certificate in addition to its normal roots
        # (verified with Claude Code 2.1.x; OTEL_EXPORTER_OTLP_CERTIFICATE is not honoured).
        env["NODE_EXTRA_CA_CERTS"] = cfg["claude_ca_bundle"]
    return env, helper


def _build_claude_ca_bundle(paths, cfg, settings_env):
    """Pinned server certificate plus any CA file the user already gave Claude Code or Node."""
    bundle = os.path.join(paths.base, "claude-extra-ca.pem")
    parts = []
    with open(cfg["ca_file"], encoding="ascii") as f:
        parts.append(f.read().strip())
    for existing in (settings_env.get("NODE_EXTRA_CA_CERTS"), os.environ.get("NODE_EXTRA_CA_CERTS")):
        if existing and os.path.abspath(existing) != os.path.abspath(bundle) and os.path.isfile(existing):
            try:
                with open(existing, encoding="utf-8", errors="replace") as f:
                    text = f.read().strip()
                if text and text not in parts:
                    parts.append(text)
            except OSError:
                pass
    _atomic_write(bundle, "\n".join(parts) + "\n")
    return bundle


def _read_settings(path):
    if not os.path.exists(path):
        return {}
    with open(path, encoding="utf-8") as f:
        text = f.read()
    try:
        data = json.loads(text) if text.strip() else {}
    except ValueError:
        raise AgentError(f"{path} is not valid JSON; fix it first. Nothing was changed.")
    if not isinstance(data, dict):
        raise AgentError(f"{path} is not a JSON object; nothing was changed.")
    return data


def cmd_configure_otel(args, paths):
    cfg, _ = _require_enrolled(paths)
    settings = _read_settings(paths.settings)
    env = settings.get("env") if isinstance(settings.get("env"), dict) else {}
    if cfg.get("ca_file"):
        cfg["claude_ca_bundle"] = _build_claude_ca_bundle(paths, cfg, env)
    env_want, helper = _managed_settings(cfg)
    prev = cfg.setdefault("otel_previous", {"env": {}, "otelHeadersHelper": None, "recorded": False})
    first = not prev.get("recorded")
    changed = False
    for k, v in env_want.items():
        if k not in prev["env"]:
            prev["env"][k] = env.get(k)  # None = key was absent
        if env.get(k) != v:
            env[k] = v
            changed = True
    if first:
        prev["otelHeadersHelper"] = settings.get("otelHeadersHelper")
        prev["recorded"] = True
    if settings.get("otelHeadersHelper") != helper:
        settings["otelHeadersHelper"] = helper
        changed = True
    settings["env"] = env
    if changed:
        if os.path.exists(paths.settings):
            backup = f"{paths.settings}.synergia-backup-{int(time.time())}"
            shutil.copy2(paths.settings, backup)
            print(f"Backed up existing Claude settings to {backup}")
        _atomic_write(paths.settings, json.dumps(settings, indent=2) + "\n")
        print(f"Merged Synergia telemetry settings into {paths.settings} (other settings untouched).")
    else:
        print("Claude telemetry settings already configured.")
    cfg["otel_configured"] = True
    save_config(paths, cfg)
    return 0


def cmd_unconfigure_otel(args, paths):
    cfg = load_config(paths)
    if not cfg.get("server") or not os.path.exists(paths.settings):
        print("No Synergia telemetry settings to remove.")
        return 0
    settings = _read_settings(paths.settings)
    env_want, helper = _managed_settings(cfg)
    prev = cfg.get("otel_previous") or {"env": {}}
    env = settings.get("env") if isinstance(settings.get("env"), dict) else {}
    for k, v in env_want.items():
        if env.get(k) == v:  # only undo values this agent set and nobody changed since
            old = prev.get("env", {}).get(k)
            if old is None:
                env.pop(k, None)
            else:
                env[k] = old
    if settings.get("otelHeadersHelper") == helper:
        if prev.get("otelHeadersHelper"):
            settings["otelHeadersHelper"] = prev["otelHeadersHelper"]
        else:
            settings.pop("otelHeadersHelper", None)
    if env:
        settings["env"] = env
    else:
        settings.pop("env", None)
    shutil.copy2(paths.settings, f"{paths.settings}.synergia-backup-{int(time.time())}")
    _atomic_write(paths.settings, json.dumps(settings, indent=2) + "\n")
    cfg["otel_configured"] = False
    save_config(paths, cfg)
    print("Removed Synergia telemetry settings; your previous values were restored.")
    return 0


def cmd_verify_telemetry(args, paths):
    """Start one zero-token Claude Code session and wait for its metrics at the server."""
    cfg, cred = _require_enrolled(paths)
    start = int(time.time()) - 5
    fast = json.dumps({"env": {"OTEL_METRIC_EXPORT_INTERVAL": "2000"}})
    _run([args.claude, "-p", "/usage", "--no-session-persistence", "--settings", fast,
          "--output-format", "json"], args.timeout)
    deadline = time.time() + args.wait
    while time.time() < deadline:
        code, st = http("GET", cfg["server"] + "/ingest/v1/status", token=cred, ca_file=cfg.get("ca_file"))
        if code == 200 and (st.get("last_otel_at") or 0) >= start:
            print("Telemetry verified: metrics from this computer reached the Synergia server"
                  + (" and your Claude account was linked." if st.get("account_uuid_bound") else "."))
            return 0
        time.sleep(3)
    raise AgentError("No telemetry has arrived yet. Usage data will start flowing the next time Claude Code is "
                     "restarted; the dashboard shows when it arrives.")


def cmd_status(args, paths):
    cfg, cred = load_config(paths), load_credential(paths)
    out = {"enrolled": bool(cfg.get("server") and cred), "server": cfg.get("server"),
           "employee": cfg.get("full_name"), "email": cfg.get("email"),
           "credential_expires_at": cfg.get("credential_expires_at"),
           "last_report_at": cfg.get("last_report_at"), "otel_configured": cfg.get("otel_configured", False),
           "agent_version": AGENT_VERSION, "agent_path": os.path.abspath(__file__)}
    if out["enrolled"]:
        try:
            code, st = http("GET", cfg["server"] + "/ingest/v1/status", token=cred, ca_file=cfg.get("ca_file"))
            out["server_status"] = st if code == 200 else {"error": f"HTTP {code}: {st.get('detail')}"}
        except AgentError as exc:
            out["server_status"] = {"error": str(exc)}
    if args.json:
        print(json.dumps(out, indent=2))
    else:
        for k, v in out.items():
            if k.endswith("_at") and isinstance(v, int):
                v = time.strftime("%Y-%m-%d %H:%M %Z", time.localtime(v))
            print(f"{k:24} {v}")
    ok = out["enrolled"] and "error" not in (out.get("server_status") or {"error": 1})
    return 0 if ok else 1


def cmd_rotate(args, paths):
    cfg, cred = _require_enrolled(paths)
    code, resp = http("POST", cfg["server"] + "/ingest/v1/rotate", token=cred, ca_file=cfg.get("ca_file"))
    if code != 200:
        raise AgentError(f"Rotation refused (HTTP {code}): {resp.get('detail')}")
    _atomic_write(paths.credential, resp["credential"], private=True)
    cfg["credential_expires_at"] = resp["credential_expires_at"]
    save_config(paths, cfg)
    print("Credential rotated.")
    return 0


def cmd_uninstall(args, paths):
    cfg, cred = load_config(paths), load_credential(paths)
    cmd_unconfigure_otel(args, paths)
    if cfg.get("server") and cred and not args.keep_server_access:
        try:
            code, _ = http("POST", cfg["server"] + "/ingest/v1/deactivate", token=cred, ca_file=cfg.get("ca_file"))
            print("Server access revoked." if code == 200 else f"Could not revoke server access (HTTP {code}); "
                  "ask your administrator to revoke it.")
        except AgentError as exc:
            print(f"Could not reach the server to revoke access ({exc}); ask your administrator to revoke it.")
    for f in (paths.credential, paths.config):
        try:
            os.remove(f)
        except OSError:
            pass
    print("Synergia agent data removed from this computer.")
    return 0


COMMANDS = {
    "enroll": cmd_enroll, "report": cmd_report, "otel-headers": cmd_otel_headers,
    "configure-otel": cmd_configure_otel, "unconfigure-otel": cmd_unconfigure_otel,
    "verify-telemetry": cmd_verify_telemetry, "status": cmd_status, "rotate": cmd_rotate,
    "uninstall": cmd_uninstall, "preflight": cmd_preflight,
}


def main_enrolled(argv):
    p = argparse.ArgumentParser(prog="synergia-quota-agent.py")
    p.add_argument("command", choices=sorted(COMMANDS))
    p.add_argument("--server", help="Synergia ingestion URL (enroll).")
    p.add_argument("--ca-file", help="Internal CA bundle for https servers.")
    p.add_argument("--accept-disclosure", dest="yes", action="store_true",
                   help="Record authorization without an interactive prompt (managed rollout).")
    p.add_argument("--claude", default=shutil.which("claude") or "claude")
    p.add_argument("--timeout", type=int, default=90)
    p.add_argument("--wait", type=int, default=90, help="verify-telemetry wait, seconds.")
    p.add_argument("--quiet", action="store_true")
    p.add_argument("--json", action="store_true")
    p.add_argument("--keep-server-access", action="store_true")
    p.add_argument("--networks", default="", help="Approved office networks, for diagnostics (preflight).")
    args = p.parse_args(argv)
    if args.command in ("enroll", "preflight") and not args.server:
        p.error(f"{args.command} needs --server")
    try:
        return COMMANDS[args.command](args, Paths())
    except AgentError as exc:
        if args.command == "otel-headers":
            print("{}")
            return 0
        print(f"Synergia agent: {exc}", file=sys.stderr)
        return 1


# ============================================================ legacy CLI
def main_legacy(argv):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--claude", default=shutil.which("claude") or "claude", help="Path to the claude CLI.")
    p.add_argument("--push", metavar="URL", help="Synergia API base URL, e.g. https://synergia.example:8443")
    p.add_argument("--write", metavar="PATH", help="Write the observation JSON to this file.")
    p.add_argument("--timeout", type=int, default=90)
    args = p.parse_args(argv)
    if args.push and not args.push.startswith(("https://", "http://127.0.0.1", "http://localhost")):
        print("Refusing plaintext push to a non-loopback URL; use https://.", file=sys.stderr)
        return 2
    try:
        obs = observe(args.claude, args.timeout)
        if args.write:
            write_file(obs, args.write)
        if args.push:
            key = os.environ.get("SYNERGIA_REPORTER_KEY", "")
            if not key:
                raise AgentError("Set SYNERGIA_REPORTER_KEY in the environment to push.")
            push(obs, args.push, key, args.timeout)
        if not (args.push or args.write):
            print(json.dumps(obs, indent=2))
        else:
            summary = ", ".join(f"{l['kind']} {l['percent']:g}%" for l in obs["limits"]) or "no limits reported"
            print(f"Synergia quota agent: {summary}")
    except AgentError as exc:
        print(f"Synergia quota agent: {exc}", file=sys.stderr)
        return 1
    return 0


def main():
    argv = sys.argv[1:]
    if argv and argv[0] in COMMANDS:
        return main_enrolled(argv)
    return main_legacy(argv)


if __name__ == "__main__":
    sys.exit(main())
