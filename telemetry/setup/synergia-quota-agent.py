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

Usage:
  synergia-quota-agent.py                 # print the sanitized observation (dry run)
  synergia-quota-agent.py --push URL      # POST to the Synergia API (key from env)
  synergia-quota-agent.py --write PATH    # write the observation to a local file

The reporter key is read from the SYNERGIA_REPORTER_KEY environment variable,
never from the command line (so it does not appear in process listings).
"""
import argparse
import datetime as dt
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

SCHEMA = 1
_KIND = re.compile(r"^[a-z0-9_.:-]{1,40}$")
# Force telemetry off for the probe so it never inflates OTel session counts.
_PROBE_SETTINGS = json.dumps({"env": {
    "CLAUDE_CODE_ENABLE_TELEMETRY": "0",
    "OTEL_METRICS_EXPORTER": "none",
    "OTEL_LOGS_EXPORTER": "none",
}})


class AgentError(RuntimeError):
    pass


def _run(cmd, timeout):
    try:
        proc = subprocess.run(
            cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True,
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


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--claude", default=shutil.which("claude") or "claude", help="Path to the claude CLI.")
    p.add_argument("--push", metavar="URL", help="Synergia API base URL, e.g. https://synergia.example:8443")
    p.add_argument("--write", metavar="PATH", help="Write the observation JSON to this file.")
    p.add_argument("--timeout", type=int, default=90)
    args = p.parse_args()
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


if __name__ == "__main__":
    sys.exit(main())
