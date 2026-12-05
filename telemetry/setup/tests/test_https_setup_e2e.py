"""HTTPS single-file onboarding end-to-end test (no SSH), synthetic identities only.

Generates a pinned gateway certificate with deploy/tls/make-gateway-cert.sh, serves the
ingestion gateway over HTTPS, renders the personalised one-file setup exactly as the admin
dashboard does, and runs it the way an employee would (`bash ~/Downloads/synergia-setup.sh`),
with a fake Claude Code that, like the real one, trusts only system roots plus
NODE_EXTRA_CA_CERTS. Also renders the Windows Synergia-Setup.cmd and checks its structure.
Run from the repo root:
    backend/.venv/bin/python telemetry/setup/tests/test_https_setup_e2e.py
"""
import json, os, shutil, ssl, subprocess, sys, tempfile, threading, time
from http.server import BaseHTTPRequestHandler, HTTPServer

S = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(S, "..", "..", ".."))
TMP = tempfile.mkdtemp(prefix="synergia-https-e2e-")
PORT, ROGUE_PORT, COLLECTOR = 18843, 18844, 18899
SERVER = f"https://127.0.0.1:{PORT}"

# Pinned certificate for 127.0.0.1, plus an unrelated "rogue" certificate for the same address.
for name in ("tls", "rogue"):
    subprocess.run(["bash", REPO + "/deploy/tls/make-gateway-cert.sh", "--ip", "127.0.0.1", "--out", f"{TMP}/{name}"],
                   check=True, capture_output=True)
CERT, KEY = f"{TMP}/tls/gateway.pem", f"{TMP}/tls/gateway.key"

os.environ.update({"SYNERGIA_DATA_DIR": TMP + "/data", "SYNERGIA_DATABASE_URL": f"sqlite:///{TMP}/e2e.db",
                   "SYNERGIA_SECRET_PEPPER": "e2e", "SYNERGIA_ORG_ID": "org-synthetic-1", "SYNERGIA_ALERTS": "0",
                   "SYNERGIA_ENV": "production",
                   "SYNERGIA_COLLECTOR_OTLP_URL": f"http://127.0.0.1:{COLLECTOR}", "SYNERGIA_API_KEYS": "a:admin",
                   "SYNERGIA_PUBLIC_INGEST_URL": SERVER, "SYNERGIA_INGEST_TRUST_FILE": CERT,
                   "SYNERGIA_GATEWAY_ALLOWED_CIDRS": "192.168.20.0/24,192.168.70.0/24"})
sys.path.insert(0, REPO + "/backend")

got = []
class Collector(BaseHTTPRequestHandler):
    def do_POST(self):
        got.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
        self.send_response(200); self.send_header("Content-Type", "application/json"); self.end_headers(); self.wfile.write(b"{}")
    def log_message(self, *a): pass
threading.Thread(target=HTTPServer(("127.0.0.1", COLLECTOR), Collector).serve_forever, daemon=True).start()

import uvicorn
from app import onboarding
from app.gateway import app
from app.runtime import store

def serve(port, cert, key):
    srv = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning",
                                        ssl_certfile=cert, ssl_keyfile=key, lifespan="on" if port == PORT else "off"))
    threading.Thread(target=srv.run, daemon=True).start()
    while not srv.started: time.sleep(0.1)
serve(PORT, CERT, KEY)
serve(ROGUE_PORT, f"{TMP}/rogue/gateway.pem", f"{TMP}/rogue/gateway.key")

ok = 0
def check(name, cond, out=""):
    global ok
    if not cond:
        print("FAILED:", name, "\n", str(out)[-2000:]); sys.exit(1)
    ok += 1; print("  ok:", name)

def employee(name, email, os_name="linux"):
    e = store.create_employee({"full_name": name, "email": email, "team": "QA", "os": os_name}, "test")
    tok, _ = store.create_invitation(e["id"], 24, "test")
    return e, tok

def home(name, extra_env=None):
    h = os.path.join(TMP, name); os.makedirs(h + "/.local/bin"); os.makedirs(h + "/.claude"); os.makedirs(h + "/Downloads")
    shutil.copy(S + "/fake_claude.py", h + "/.local/bin/claude")
    json.dump({"model": "opus", "env": {"FOO": "bar", **(extra_env or {})}}, open(h + "/.claude/settings.json", "w"))
    return h

def run(h, script, args, email):
    env = {"HOME": h, "PATH": h + "/.local/bin:/usr/bin:/bin", "SYNERGIA_SCHEDULER": "none", "FAKE_CLAUDE_EMAIL": email}
    p = subprocess.run(["bash", script, *args], env=env, capture_output=True, text=True, timeout=300, stdin=subprocess.DEVNULL)
    return p.returncode, p.stdout + p.stderr

# ---------------------------------------------------------------- transport checks
ctx = ssl.create_default_context(cafile=CERT)
import urllib.request
check("gateway serves HTTPS with the pinned certificate",
      urllib.request.urlopen(SERVER + "/healthz", context=ctx).status == 200)
try:
    urllib.request.urlopen(f"https://127.0.0.1:{ROGUE_PORT}/healthz", context=ctx); rogue_ok = True
except (ssl.SSLError, urllib.error.URLError):
    rogue_ok = False
check("a different certificate for the same address is rejected", not rogue_ok)
try:
    urllib.request.urlopen(SERVER + "/healthz", context=ssl.create_default_context()); sys_ok = True
except (ssl.SSLError, urllib.error.URLError):
    sys_ok = False
check("not trusted without the pin (verification on)", not sys_ok)

# ---------------------------------------------------------------- one-file Linux/macOS setup
e1, t1 = employee("Synthetic Https", "synthetic.https@example.com")
name, body = onboarding.render_package("linux", token=t1)
check("setup file name", name == "synergia-setup.sh")
check("setup file embeds server, token, agent, pin and approved networks",
      SERVER in body and t1 in body and "SYNERGIA_AGENT_B64=\"IyEv" in body and "SYNERGIA_TRUST_B64=\"LS0t" in body
      and 'SYNERGIA_NETWORKS="192.168.20.0/24,192.168.70.0/24"' in body)
check("no SSH tunnel step", onboarding.tunnel_command() is None and "SSH" not in " ".join(onboarding.instructions("windows")))
corp_ca = f"{TMP}/rogue/gateway.pem"  # stands in for an existing corporate CA bundle
h1 = home("h1", {"NODE_EXTRA_CA_CERTS": corp_ca})
setup = h1 + "/Downloads/synergia-setup.sh"
open(setup, "w").write(body)
rc, out = run(h1, setup, ["--accept-disclosure"], "synthetic.https@example.com")
check("employee runs one file: install completes over HTTPS", rc == 0 and "Installation complete" in out, out)
check("preflight verified account, TLS and invitation before the disclosure",
      out.index("Connected securely") < out.index("DISCLOSURE") and "Invitation for Synthetic Https (valid)" in out
      and "signed in as synthetic.https@example.com" in out, out)
check("success summary shown", "OK  First subscription-limits report sent" in out and "Reports every 15 minutes" in out, out)
check("telemetry verified through HTTPS", "Telemetry verified" in out, out)
agent_home = h1 + "/.config/synergia-agent"
cfg = json.load(open(agent_home + "/config.json"))
check("agent pins the server certificate", cfg["server"] == SERVER and open(cfg["ca_file"]).read() == open(CERT).read())
check("temporary trust file removed", not os.path.exists(agent_home + "/server-trust-install.pem"))
st = json.load(open(h1 + "/.claude/settings.json"))
bundle = st["env"].get("NODE_EXTRA_CA_CERTS", "")
check("Claude Code trusts the pin via NODE_EXTRA_CA_CERTS", bundle.startswith(agent_home)
      and open(CERT).read().strip() in open(bundle).read(), st)
check("existing NODE_EXTRA_CA_CERTS content kept in the bundle", open(corp_ca).read().strip() in open(bundle).read())
check("endpoint is the HTTPS gateway", st["env"]["OTEL_EXPORTER_OTLP_METRICS_ENDPOINT"] == SERVER + "/ingest/v1/metrics")
check("unrelated settings untouched", st["model"] == "opus" and st["env"]["FOO"] == "bar")
emp = store.get_employee(e1["id"])
check("server: quota, telemetry and account bound", emp["last_quota_at"] and emp["last_otel_at"] and emp["account_uuid"], emp)
check("collector got metrics without user.email",
      got and all(a["key"] != "user.email" for m in got for rm in m["resourceMetrics"] for sm in rm["scopeMetrics"]
                  for mm in sm["metrics"] for dp in mm["sum"]["dataPoints"] for a in dp["attributes"]))
saved = agent_home + "/bin/synergia-install.sh"
check("installer kept for later use without the token", os.path.exists(saved) and t1 not in open(saved).read())
rc, out = run(h1, saved, ["status"], "synthetic.https@example.com")
check("status from saved installer", rc == 0 and "enrolled                 True" in out and "error" not in out, out)
rc, out = run(h1, setup, ["--accept-disclosure"], "synthetic.https@example.com")
check("running the setup file again is safe (idempotent)", rc == 0 and "Installation complete" in out, out)
rc, out = run(h1, saved, ["uninstall"], "synthetic.https@example.com")
st = json.load(open(h1 + "/.claude/settings.json"))
check("uninstall restores original NODE_EXTRA_CA_CERTS", rc == 0 and st["env"].get("NODE_EXTRA_CA_CERTS") == corp_ca, out)
check("uninstall revoked server access", store.active_credential(e1["id"]) is None)

# ---------------------------------------------------------------- MITM: wrong server certificate
e2, t2 = employee("Synthetic Mitm", "synthetic.mitm@example.com")
h2 = home("h2")
_, body2 = onboarding.render_package("linux", token=t2)
mitm = h2 + "/Downloads/synergia-setup.sh"
open(mitm, "w").write(body2.replace(SERVER, f"https://127.0.0.1:{ROGUE_PORT}"))
rc, out = run(h2, mitm, ["--accept-disclosure"], "synthetic.mitm@example.com")
check("server with a different certificate refused; nothing enrolled",
      rc != 0 and store.active_credential(e2["id"]) is None and "certificate" in out.lower(), out)
check("token not consumed by the refused attempt", store.redeem_invitation(t2)[0] is not None)

# ---------------------------------------------------------------- network failure, then retry
e4, t4 = employee("Synthetic Retry", "synthetic.retry@example.com")
h4 = home("h4")
_, body4 = onboarding.render_package("linux", token=t4)
down = h4 + "/Downloads/synergia-setup.sh"
open(down, "w").write(body4.replace(SERVER, "https://127.0.0.1:18849"))   # nothing listens there
t0 = time.time()
rc, out = run(h4, down, ["--accept-disclosure"], "synthetic.retry@example.com")
check("server unreachable: retried, then a clear message; nothing changed",
      rc != 0 and out.count("Retrying in") == 2 and "Could not reach the Synergia server" in out
      and "can be used again" in out and "DISCLOSURE" not in out and time.time() - t0 >= 20, out)
check("unreachable attempt did not use the invitation", store.redeem_invitation(t4)[0] is not None)
open(down, "w").write(body4)
rc, out = run(h4, down, ["--accept-disclosure", "--no-telemetry-check"], "synthetic.retry@example.com")
check("same file works once the network is back", rc == 0 and "Installation complete" in out, out)

# ---------------------------------------------------------------- real office address (192.168.70.32)
import socket as _s
LAN_IP = "192.168.70.32"
try:
    with _s.socket() as probe:
        probe.bind((LAN_IP, 0))
    lan = True
except OSError:
    lan = False
if lan:
    from app import gateway as gwmod
    LAN_PORT = 18845
    subprocess.run(["bash", REPO + "/deploy/tls/make-gateway-cert.sh", "--ip", LAN_IP, "--out", f"{TMP}/lan"],
                   check=True, capture_output=True)
    srv = uvicorn.Server(uvicorn.Config(app, host=LAN_IP, port=LAN_PORT, log_level="warning", lifespan="off",
                                        ssl_certfile=f"{TMP}/lan/gateway.pem", ssl_keyfile=f"{TMP}/lan/gateway.key"))
    threading.Thread(target=srv.run, daemon=True).start()
    while not srv.started: time.sleep(0.1)
    LAN_SERVER = f"https://{LAN_IP}:{LAN_PORT}"
    import base64 as _b64
    e5, t5 = employee("Synthetic Office", "synthetic.office@example.com")
    h5 = home("h5")
    _, body5 = onboarding.render_package("linux", token=t5)
    pem = open(f"{TMP}/lan/gateway.pem").read()
    body5 = (body5.replace(SERVER, LAN_SERVER)
             .replace(_b64.b64encode(onboarding.trust_pem().encode()).decode(), _b64.b64encode(pem.encode()).decode()))
    f5 = h5 + "/Downloads/synergia-setup.sh"
    open(f5, "w").write(body5)
    saved = gwmod.ALLOWED_NETS
    gwmod.ALLOWED_NETS = gwmod._parse_cidrs("192.168.20.0/24")          # this computer's subnet not approved
    rc, out = run(h5, f5, ["--accept-disclosure", "--no-telemetry-check"], "synthetic.office@example.com")
    check("computer outside approved networks: clear message with its address, nothing enrolled",
          rc != 0 and "not on an approved office network" in out and LAN_IP in out and "192.168.20.0/24" in out
          and "DISCLOSURE" not in out and store.redeem_invitation(t5)[0] is not None, out)
    gwmod.ALLOWED_NETS = gwmod._parse_cidrs("192.168.20.0/24,192.168.70.0/24")
    rc, out = run(h5, f5, ["--accept-disclosure", "--no-telemetry-check"], "synthetic.office@example.com")
    check("from 192.168.70.0/24 (real non-loopback address): enrolled over HTTPS",
          rc == 0 and "Installation complete" in out and store.get_employee(e5["id"])["status"] == "active", out)
    check("the server's own address is not counted as office-computer evidence",
          "192.168.70.0/24" not in (store.kv_get("gateway_seen", {}) or {}))
    gwmod.ALLOWED_NETS = saved
    srv.should_exit = True
else:
    print("  skipped: 192.168.70.32 not on this host")

# ---------------------------------------------------------------- Windows one-file setup
e3, t3 = employee("Synthetic Windows", "synthetic.win@example.com", "windows")
wname, wbody = onboarding.render_package("windows", token=t3)
check("Windows file is Synergia-Setup.cmd with CRLF", wname == "Synergia-Setup.cmd" and "\r\n" in wbody and "\n" not in wbody.replace("\r\n", ""))
check("cmd wrapper runs PowerShell without admin and pauses", wbody.startswith("@echo off") and "-ExecutionPolicy Bypass" in wbody
      and "\r\npause\r\n" in wbody)
marker = wbody.rfind(onboarding.PS1_MARKER)
ps1 = wbody[marker + len(onboarding.PS1_MARKER):].lstrip()
check("embedded PowerShell installer extracted", ps1.startswith("<#") and t3 in ps1 and f"$ServerDefault = '{SERVER}'" in ps1)
check("marker appears once outside the wrapper command", wbody.count(onboarding.PS1_MARKER) == 1)
open(f"{TMP}/Synergia-Setup.cmd", "w", newline="").write(wbody)
print(f"\nHTTPS setup e2e: all {ok} checks passed.\nWindows file for parse check: {TMP}/Synergia-Setup.cmd")
