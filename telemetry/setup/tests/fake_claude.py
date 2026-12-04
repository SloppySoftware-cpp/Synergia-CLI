#!/usr/bin/env python3
"""Synthetic stand-in for the claude CLI (test only). Identity from FAKE_CLAUDE_EMAIL."""
import json, os, ssl, subprocess, sys, time, urllib.request
email = os.environ.get("FAKE_CLAUDE_EMAIL", "synthetic.user@example.com")
a = sys.argv[1:]
if a[:2] == ["auth", "status"]:
    print(json.dumps({"loggedIn": True, "authMethod": "claude.ai", "email": email, "orgId": os.environ.get("FAKE_CLAUDE_ORG", "org-synthetic-1"),
                      "orgName": "Synthetic Org", "subscriptionType": "team"})); sys.exit(0)
if a[:2] == ["-p", "/usage"]:
    flag = json.loads(a[a.index("--settings") + 1]) if "--settings" in a else {}
    if "stream-json" in a:
        print(json.dumps({"type": "system"}))
        print(json.dumps({"type": "assistant", "usage_report": {"rate_limits": {"limits": [
            {"kind": "session", "percent": 42, "resets_at": "2099-01-01T00:00:00Z", "severity": "normal", "is_active": True},
            {"kind": "weekly_all", "percent": 17, "resets_at": "2099-01-05T00:00:00Z", "severity": "normal"}],
            "extra_usage": {"is_enabled": False}}}}))
    st = json.load(open(os.path.expanduser("~/.claude/settings.json"))) if os.path.exists(os.path.expanduser("~/.claude/settings.json")) else {}
    env = {**(st.get("env") or {}), **(flag.get("env") or {})}
    if (env.get("CLAUDE_CODE_ENABLE_TELEMETRY") == "1" and env.get("OTEL_METRICS_EXPORTER") == "otlp"
            and not os.environ.get("FAKE_CLAUDE_NO_OTEL")):
        hdr = json.loads(subprocess.run(st["otelHeadersHelper"], shell=True, capture_output=True, text=True).stdout or "{}")
        dp = {"attributes": [{"key": k, "value": {"stringValue": v}} for k, v in
              (("user.account_uuid", "uuid-" + email.split("@")[0]), ("organization.id", "org-synthetic-1"), ("user.email", email))],
              "asDouble": 1, "timeUnixNano": str(time.time_ns())}
        body = {"resourceMetrics": [{"resource": {"attributes": []}, "scopeMetrics": [{"scope": {"name": "com.anthropic.claude_code"},
                "metrics": [{"name": "claude_code.session.count", "sum": {"aggregationTemporality": 2, "isMonotonic": True, "dataPoints": [dp]}}]}]}]}
        req = urllib.request.Request(env["OTEL_EXPORTER_OTLP_METRICS_ENDPOINT"], data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json", **hdr}, method="POST")
        # Like Claude Code: system roots plus NODE_EXTRA_CA_CERTS (verification always on).
        ctx = ssl.create_default_context()
        if env.get("NODE_EXTRA_CA_CERTS"):
            ctx.load_verify_locations(cafile=env["NODE_EXTRA_CA_CERTS"])
        urllib.request.urlopen(req, timeout=10, context=ctx).read()
    if "stream-json" not in a:
        print(json.dumps({"type": "result", "result": "ok"}))
    sys.exit(0)
sys.exit(2)
