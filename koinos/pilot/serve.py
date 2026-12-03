"""Read-only Synergia pilot web server. LAN HTTP is demo-only; live data stays loopback."""
import argparse
import datetime as dt
import json
import os
import sys
import threading
import time
import urllib.parse
import urllib.error
import urllib.request
import math
import ipaddress
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

HTML = Path(__file__).with_name("index.html")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
API = "https://api.anthropic.com"
API_VERSION = "2026-10-21"  # Version shown in the official analytics API examples.
KEY_ENV = {"console": "ANTHROPIC_ADMIN_KEY", "enterprise": "ANTHROPIC_ANALYTICS_KEY"}
CACHE_SECONDS = 600

def enterprise_report(day, key, opener=urllib.request.urlopen):
    """Per-user Claude Code activity for one UTC day (Claude Enterprise Analytics API)."""
    rows, cursor, seen = [], None, set()
    for _ in range(100):
        q = {"date": day, "limit": 1000}
        if cursor:
            q["page"] = cursor
        req = urllib.request.Request(API + "/v1/organizations/analytics/users?" + urllib.parse.urlencode(q),
            headers={"x-api-key": key, "anthropic-version": API_VERSION, "User-Agent": "Synergia CLI/0.3"})
        with opener(req, timeout=20) as r:
            page = json.load(r)
        if not isinstance(page.get("data"), list):
            raise ValueError("Unexpected analytics schema")
        for row in page["data"]:
            user = row.get("user") or {}
            core = ((row.get("claude_code_metrics") or {}).get("core_metrics")) or {}
            loc = core.get("lines_of_code") or {}
            email = user.get("email_address")
            if not isinstance(email, str) or not email:
                continue
            rows.append({"actor": email, "sessions": int(core.get("distinct_session_count") or 0),
                "commits": int(core.get("commit_count") or 0), "pull_requests": int(core.get("pull_request_count") or 0),
                "lines_added": int(loc.get("added_count") or 0), "last_activity_date": row.get("last_activity_date")})
        if not page.get("has_more"):
            break
        cursor = page.get("next_page")
        if not cursor or cursor in seen:
            raise ValueError("Invalid pagination cursor")
        seen.add(cursor)
    else:
        raise ValueError("Pagination safety limit exceeded")
    rows.sort(key=lambda x: (x["sessions"], x["actor"]))
    return {"date_utc": day, "source": "Claude Enterprise Analytics API", "remaining_quota": None, "rows": rows}

def console_report(day, key):
    from usage_report import report
    return report(day, key)

class Analytics:
    """Server-side analytics fetch with a short cache. The key never reaches the browser."""
    def __init__(self, kind, key, fetch=None):
        self.kind, self.key = kind, key
        self.fetch = fetch or (enterprise_report if kind == "enterprise" else console_report)
        self.cache, self.lock = {}, threading.Lock()
    def get(self, day):
        day = dt.date.fromisoformat(day).isoformat()
        today = dt.datetime.now(dt.timezone.utc).date()
        if not today - dt.timedelta(days=90) <= dt.date.fromisoformat(day) <= today:
            raise ValueError("Date out of range")
        with self.lock:
            hit = self.cache.get(day)
            if hit and time.time() - hit[0] < CACHE_SECONDS:
                return hit[1]
        data = self.fetch(day, self.key)
        with self.lock:
            self.cache[day] = (time.time(), data)
        return data

def finite(value):
    return type(value) in (int, float) and math.isfinite(value)

def sanitize(data):
    if not isinstance(data, dict) or data.get("source") != "claude_code_statusline":
        raise ValueError("Invalid source")
    stamp = data.get("observed_at")
    windows = data.get("windows")
    if not finite(stamp) or not 0 <= stamp <= 253402300799 or not isinstance(windows, dict):
        raise ValueError("Invalid observation")
    result = {}
    for key in ("five_hour", "seven_day"):
        w = windows.get(key)
        if w is None:
            result[key] = None
            continue
        if not isinstance(w, dict):
            raise ValueError("Invalid window")
        p, reset = w.get("used_percentage"), w.get("resets_at")
        if not finite(p) or not 0 <= p <= 100 or not finite(reset) or not 0 <= reset <= 253402300799:
            raise ValueError("Invalid window")
        result[key] = {"used_percentage": p, "resets_at": reset}
    return {"source": "claude_code_statusline", "observed_at": stamp, "windows": result}

def read_snapshot(path):
    with path.open("rb") as f:
        raw = f.read(16385)
    if len(raw) > 16384:
        raise ValueError("Oversized snapshot")
    return sanitize(json.loads(raw))

def create_server(bind, port, snapshot=None, analytics=None):
    address = ipaddress.ip_address(bind)
    if address.version != 4:
        raise ValueError("Use an IPv4 address")
    if (snapshot is not None or analytics is not None) and not address.is_loopback:
        raise ValueError("Live mode requires loopback. Use an SSH tunnel or approved authenticated HTTPS proxy.")
    status = json.dumps({"live": address.is_loopback, "snapshot": snapshot is not None,
                         "analytics": analytics.kind if analytics else None}).encode()
    page = HTML.read_bytes()
    # Exact allowlist; never serve an arbitrary filesystem path.
    class Handler(BaseHTTPRequestHandler):
        def send_body(self, code, content_type, body):
            self.send_response(code)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Content-Security-Policy", "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'")
            self.end_headers()
            self.wfile.write(body)
        def do_GET(self):
            host = self.headers.get("Host", "")
            # Prevent access via an unexpected host / DNS rebinding.
            valid_hosts = {f"{bind}:{self.server.server_port}"}
            if address.is_loopback:
                valid_hosts |= {f"localhost:{self.server.server_port}", f"127.0.0.1:{self.server.server_port}"}
            if host not in valid_hosts:
                return self.send_body(403, "text/plain", b"Invalid host")
            path = urlsplit(self.path).path
            if path == "/":
                return self.send_body(200, "text/html; charset=utf-8", page)
            if path == "/health":
                return self.send_body(200, "application/json", b'{"status":"ok"}')
            if path == "/api/status":
                return self.send_body(200, "application/json", status)
            if path == "/api/analytics":
                if analytics is None:
                    return self.send_body(404, "application/json", b'{"error":"No analytics key configured"}')
                day = urllib.parse.parse_qs(urlsplit(self.path).query).get("date", [""])[0]
                try:
                    data = analytics.get(day)
                    return self.send_body(200, "application/json", json.dumps(data).encode())
                except ValueError:
                    return self.send_body(400, "application/json", b'{"error":"Invalid date or response"}')
                except urllib.error.HTTPError as e:
                    msg = {401: "Key rejected", 403: "Key lacks permission or plan does not include this API",
                           404: "Endpoint not available for this organization"}.get(e.code, "Upstream error")
                    return self.send_body(502, "application/json", json.dumps({"error": msg, "upstream_status": e.code}).encode())
                except (OSError, KeyError, TypeError, ArithmeticError):
                    return self.send_body(502, "application/json", b'{"error":"Analytics unavailable"}')
            if path == "/api/snapshot":
                if snapshot is None:
                    return self.send_body(404, "application/json", b'{"error":"No server snapshot configured"}')
                try:
                    data = read_snapshot(snapshot)
                    return self.send_body(200, "application/json", json.dumps(data).encode())
                except (OSError, ValueError, TypeError, OverflowError):
                    return self.send_body(503, "application/json", b'{"error":"Snapshot unavailable"}')
            return self.send_body(404, "text/plain", b"Not found")
    return ThreadingHTTPServer((bind, port), Handler)

def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--bind", default="127.0.0.1")
    p.add_argument("--port", type=int, default=5176)
    p.add_argument("--snapshot", type=Path, help="Owner-approved sanitized snapshot. Loopback only.")
    p.add_argument("--analytics", choices=sorted(KEY_ENV),
                   help="Serve per-user history from the official API. Key read from ANTHROPIC_ADMIN_KEY (console) "
                        "or ANTHROPIC_ANALYTICS_KEY (enterprise). Loopback only.")
    args = p.parse_args()
    analytics = None
    if args.analytics:
        key = os.environ.get(KEY_ENV[args.analytics])
        if not key:
            p.error("Set " + KEY_ENV[args.analytics] + " in the service environment file.")
        analytics = Analytics(args.analytics, key)
    try:
        server = create_server(args.bind, args.port, args.snapshot, analytics)
    except (OSError, ValueError) as e:
        p.error(str(e))
    live = [x for x in ("snapshot" if args.snapshot else "", "analytics:" + args.analytics if args.analytics else "") if x]
    print(f"Synergia pilot at http://{args.bind}:{server.server_port} ({'live: ' + ', '.join(live) if live else 'preview only'})", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()

if __name__ == "__main__":
    main()
