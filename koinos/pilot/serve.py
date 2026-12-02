"""Read-only Synergia pilot web server. LAN HTTP is demo-only; live data stays loopback."""
import argparse
import json
import math
import ipaddress
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

HTML = Path(__file__).with_name("index.html")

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

def create_server(bind, port, snapshot=None):
    address = ipaddress.ip_address(bind)
    if address.version != 4:
        raise ValueError("Use an IPv4 address")
    if snapshot is not None and not address.is_loopback:
        raise ValueError("Live snapshot mode requires loopback. Use an SSH tunnel or approved authenticated HTTPS proxy.")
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
    args = p.parse_args()
    try:
        server = create_server(args.bind, args.port, args.snapshot)
    except (OSError, ValueError) as e:
        p.error(str(e))
    print(f"Synergia pilot at http://{args.bind}:{server.server_port} ({'live local snapshot' if args.snapshot else 'preview only'})", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()

if __name__ == "__main__":
    main()
