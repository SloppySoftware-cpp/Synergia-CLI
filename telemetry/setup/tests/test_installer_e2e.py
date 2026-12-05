"""Installer end-to-end test (Linux/macOS install.sh) with synthetic identities.

Isolated HOME, temporary SQLite DB, in-process gateway and fake collector; no real
Claude account or server data is touched. Run from the repo root:
    backend/.venv/bin/python telemetry/setup/tests/test_installer_e2e.py
"""
import json, os, shutil, stat, subprocess, sys, tempfile, threading, time
from http.server import BaseHTTPRequestHandler, HTTPServer
S = os.path.dirname(os.path.abspath(__file__))  # holds fake_claude.py
REPO = os.path.abspath(os.path.join(S, "..", "..", ".."))
TMP = tempfile.mkdtemp(prefix="synergia-inst-e2e-")
os.environ.update({"SYNERGIA_DATA_DIR": TMP + "/data", "SYNERGIA_DATABASE_URL": f"sqlite:///{TMP}/e2e.db",
                   "SYNERGIA_SECRET_PEPPER": "e2e", "SYNERGIA_ORG_ID": "org-synthetic-1", "SYNERGIA_ALERTS": "0",
                   "SYNERGIA_COLLECTOR_OTLP_URL": "http://127.0.0.1:18799", "SYNERGIA_API_KEYS": "a:admin"})
sys.path.insert(0, REPO + "/backend")
got = []
class C(BaseHTTPRequestHandler):
    def do_POST(self):
        got.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
        self.send_response(200); self.send_header("Content-Type", "application/json"); self.end_headers(); self.wfile.write(b"{}")
    def log_message(self, *a): pass
threading.Thread(target=HTTPServer(("127.0.0.1", 18799), C).serve_forever, daemon=True).start()
import uvicorn
from app.gateway import app
from app.runtime import store
srv = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=18798, log_level="warning"))
threading.Thread(target=srv.run, daemon=True).start()
while not srv.started: time.sleep(0.1)
SERVER = "http://127.0.0.1:18798"

def employee(name, email):
    e = store.create_employee({"full_name": name, "email": email, "team": "QA", "os": "linux"}, "test")
    tok, _ = store.create_invitation(e["id"], 24, "test")
    return e, tok

def home(name):
    h = os.path.join(TMP, name); os.makedirs(h + "/.local/bin"); os.makedirs(h + "/.claude")
    shutil.copy(S + "/fake_claude.py", h + "/.local/bin/claude")
    json.dump({"model": "opus", "env": {"FOO": "bar"}, "permissions": {"allow": ["Bash(ls)"]}}, open(h + "/.claude/settings.json", "w"))
    return h

def run(h, args, email, token=""):
    env = {"HOME": h, "PATH": h + "/.local/bin:/usr/bin:/bin", "SYNERGIA_SCHEDULER": "none", "FAKE_CLAUDE_EMAIL": email}
    if token: env["SYNERGIA_ENROLL_TOKEN"] = token
    p = subprocess.run(["bash", REPO + "/telemetry/setup/install.sh", *args], env=env, capture_output=True, text=True, timeout=300, stdin=subprocess.DEVNULL)
    return p.returncode, p.stdout + p.stderr

ok = 0
def check(name, cond, out=""):
    global ok
    if not cond:
        print("FAILED:", name, "\n", out[-1500:]); sys.exit(1)
    ok += 1; print("  ok:", name)

e1, t1 = employee("Synthetic One", "synthetic.one@example.com")
h1 = home("h1"); st_path = h1 + "/.claude/settings.json"
rc, out = run(h1, ["install", "--server", SERVER, "--accept-disclosure"], "synthetic.one@example.com", t1)
check("install completes", rc == 0 and "Installation complete" in out, out)
check("disclosure shown before enrollment", out.index("DISCLOSURE") < out.index("Enrolled as"), out)
s = json.load(open(st_path))
check("unrelated settings preserved", s["model"] == "opus" and s["env"]["FOO"] == "bar" and s["permissions"]["allow"] == ["Bash(ls)"])
check("OTel metrics configured via gateway", s["env"]["OTEL_EXPORTER_OTLP_METRICS_ENDPOINT"] == SERVER + "/ingest/v1/metrics"
      and s["env"]["OTEL_EXPORTER_OTLP_METRICS_PROTOCOL"] == "http/json" and s["env"]["OTEL_LOGS_EXPORTER"] == "none")
check("headers helper configured (no secret in settings)", "otel-headers" in s["otelHeadersHelper"] and "syn_rep_" not in json.dumps(s))
check("settings backup created", any(f.startswith("settings.json.synergia-backup-") for f in os.listdir(h1 + "/.claude")))
cred = h1 + "/.config/synergia-agent/credential"
check("credential stored mode 600", stat.S_IMODE(os.stat(cred).st_mode) == 0o600)
emp = store.get_employee(e1["id"])
check("employee active with consent", emp["status"] == "active" and emp["consent_status"] == "granted")
check("account UUID auto-discovered", emp["account_uuid"] == "uuid-synthetic.one")
check("first quota report stored", "synthetic.one@example.com" in store.quota_entries())
check("telemetry verified and forwarded", emp["last_otel_at"] and got and "user.email" not in json.dumps(got[-1]))
n_backups = len([f for f in os.listdir(h1 + "/.claude") if "synergia-backup" in f])
rc, out = run(h1, ["install", "--server", SERVER, "--accept-disclosure", "--no-telemetry-check"], "synthetic.one@example.com")
check("re-run is idempotent", rc == 0 and "Already enrolled" in out and "already configured" in out, out)
check("no extra backup on idempotent run", n_backups == len([f for f in os.listdir(h1 + "/.claude") if "synergia-backup" in f]))
rc, out = run(h1, ["status"], "synergia.one@example.com")
check("status reports enrolled and server reachable", rc == 0 and "server_status" in out and "Synthetic One" in out, out)
rc, out = run(h1, ["disable"], "synthetic.one@example.com")
s = json.load(open(st_path))
check("disable restores original settings", rc == 0 and s == {"model": "opus", "env": {"FOO": "bar"}, "permissions": {"allow": ["Bash(ls)"]}}, out + json.dumps(s))
rc, out = run(h1, ["enable"], "synthetic.one@example.com")
check("enable re-applies settings and reports", rc == 0 and "OTEL_EXPORTER_OTLP_METRICS_ENDPOINT" in open(st_path).read(), out)
rc, out = run(h1, ["uninstall"], "synthetic.one@example.com")
s = json.load(open(st_path))
check("uninstall restores settings", rc == 0 and "otelHeadersHelper" not in s and s["env"] == {"FOO": "bar"}, out)
check("uninstall revokes server access", store.get_employee(e1["id"])["status"] == "revoked")
check("uninstall removes agent data", not os.path.exists(cred) and not os.path.exists(h1 + "/.config/synergia-agent/bin"))

e2, t2 = employee("Synthetic Two", "synthetic.two@example.com")
h2 = home("h2")
rc, out = run(h2, ["install", "--server", SERVER, "--accept-disclosure"], "intruder@example.com", t2)
check("wrong signed-in account refused before the disclosure", rc != 0 and "different account" in out and "DISCLOSURE" not in out, out)
check("nothing configured after refusal", "OTEL" not in open(h2 + "/.claude/settings.json").read()
      and not os.path.exists(h2 + "/.config/synergia-agent/credential"))
check("token still usable after refusal", store.redeem_invitation(t2)[1] == "ok")
rc, out = run(h2, ["install", "--server", "http://192.0.2.10:8787", "--accept-disclosure"], "synthetic.two@example.com", t2)
check("plaintext non-loopback server refused", rc != 0 and "Refusing plaintext" in out, out)
p = subprocess.run(["bash", REPO + "/telemetry/setup/install.sh", "install", "--server", SERVER], capture_output=True, text=True,
                   env={"HOME": h2, "PATH": h2 + "/.local/bin:/usr/bin:/bin", "SYNERGIA_SCHEDULER": "none",
                        "FAKE_CLAUDE_EMAIL": "synthetic.two@example.com", "SYNERGIA_ENROLL_TOKEN": t2}, stdin=subprocess.DEVNULL)
check("no authorization without a terminal or flag", p.returncode != 0 and "Cannot ask for authorization" in p.stdout + p.stderr)
rc, out = run(h2, ["install", "--server", SERVER, "--accept-disclosure"], "synthetic.two@example.com", t2)
check("second employee installs separately", rc == 0 and store.get_employee(e2["id"])["account_uuid"] == "uuid-synthetic.two", out)
check("two employees kept separate", store.get_employee(e1["id"])["account_uuid"] != store.get_employee(e2["id"])["account_uuid"])
srv.should_exit = True
print(f"\nInstaller e2e: all {ok} checks passed.")
shutil.rmtree(TMP, ignore_errors=True)
