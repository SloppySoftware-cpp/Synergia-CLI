"""Phase 3 tests: registration, enrollment tokens, credentials, gateway ingestion,
identity checks, multi-employee separation, stale data, alerts, history, migration.

Synthetic identities only. Prometheus and the OTel Collector are mocked:
    cd backend && .venv/bin/python test_enrollment.py
"""
import os
import shutil
import tempfile

TMP = tempfile.mkdtemp(prefix="synergia-p3-")
os.environ.update({
    "SYNERGIA_API_KEYS": "adminkey:admin,viewerkey:viewer",
    "SYNERGIA_REPORTER_KEYS": "legacybound=legacy@example.com,legacyopen",
    "SYNERGIA_DATA_DIR": TMP,
    "SYNERGIA_DATABASE_URL": os.environ.get("SYNERGIA_TEST_DATABASE_URL") or f"sqlite:///{TMP}/test.db",
    "SYNERGIA_SECRET_PEPPER": "test-pepper",
    "SYNERGIA_ORG_ID": "org-synthetic-1",
    "SYNERGIA_ALERTS": "0",
    "SYNERGIA_PUBLIC_INGEST_URL": "http://127.0.0.1:8787",
    "SYNERGIA_GATEWAY_INTERNAL_URL": "http://127.0.0.1:9",  # unreachable on purpose
})

import json  # noqa: E402
import threading  # noqa: E402
import time  # noqa: E402
from http.server import BaseHTTPRequestHandler, HTTPServer  # noqa: E402

import httpx  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import alerts  # noqa: E402
from app.config import settings  # noqa: E402
from app.gateway import app as gw_app  # noqa: E402
from app.main import app as api_app  # noqa: E402
from app.models import AlertConfig  # noqa: E402
from app.runtime import store  # noqa: E402
from app.store import Store  # noqa: E402

A = {"X-API-Key": "adminkey"}
V = {"X-API-Key": "viewerkey"}
ORG = "org-synthetic-1"
collector_got = []


class FakeProm:
    async def query(self, expr, time=None):
        return []

    async def query_range(self, *a):
        return []

    async def healthy(self):
        return True

    async def aclose(self):
        pass


def collector(request: httpx.Request):
    collector_got.append(json.loads(request.content))
    return httpx.Response(200, json={})


def ident(email, org=ORG):
    return {"email": email, "org_id": org, "org_name": "Synthetic Org", "subscription_type": "team"}


def exchange_body(token, email, org=ORG, consent=True, hostname="test-host"):
    return {"token": token, "identity": ident(email, org), "host": {"hostname": hostname, "os": "linux"},
            "consent": {"granted": consent, "disclosure_version": "2026-12-04"}, "agent_version": "test"}


def obs(email, pct=50.0, wk=20.0, observed=None, reset=None, org=ORG):
    now = int(time.time())
    return {"schema": 1, "source": "claude_code_usage_report", "observed_at": observed or now,
            "subject": ident(email, org),
            "limits": [{"kind": "session", "percent": pct, "resets_at": reset or now + 3600},
                       {"kind": "weekly_all", "percent": wk, "resets_at": now + 4 * 86400}],
            "extra_usage": {"is_enabled": False}}


def otlp(uuid, email, org=ORG):
    attrs = [{"key": "user.account_uuid", "value": {"stringValue": uuid}},
             {"key": "organization.id", "value": {"stringValue": org}},
             {"key": "user.email", "value": {"stringValue": email}}] if uuid else [
             {"key": "organization.id", "value": {"stringValue": org}}]
    return {"resourceMetrics": [{"resource": {"attributes": [{"key": "service.name", "value": {"stringValue": "claude-code"}}]},
            "scopeMetrics": [{"scope": {"name": "com.anthropic.claude_code"}, "metrics": [
                {"name": "claude_code.session.count", "sum": {"aggregationTemporality": 2, "isMonotonic": True,
                 "dataPoints": [{"attributes": attrs, "asDouble": 1, "timeUnixNano": "1"}]}}]}]}]}


def as_client(app, host):
    """ASGI wrapper: present requests as coming from `host` (TestClient uses 'testclient')."""
    async def wrapped(scope, receive, send):
        if scope["type"] in ("http", "websocket"):
            scope = dict(scope, client=(host, 50000))
        await app(scope, receive, send)
    return wrapped


def run():
    ok = 0

    def check(name, cond):
        nonlocal ok
        assert cond, f"FAILED: {name}"
        ok += 1
        print("  ok:", name)

    with TestClient(api_app) as api, TestClient(as_client(gw_app, "127.0.0.1")) as gw:
        api.app.state.prom = FakeProm()
        gw_app.state.http = httpx.AsyncClient(transport=httpx.MockTransport(collector))
        B = lambda tok: {"Authorization": f"Bearer {tok}"}  # noqa: E731

        # ---------------- registration
        reg = {"full_name": "Asha Test", "email": "Asha@Example.com", "team": "DigitalX", "os": "linux",
               "employee_code": "E-001", "subscription_type": "team"}
        check("viewer cannot register -> 403", api.post("/api/employees", headers=V, json=reg).status_code == 403)
        check("invalid os -> 422", api.post("/api/employees", headers=A, json={**reg, "os": "beos"}).status_code == 422)
        r = api.post("/api/employees", headers=A, json=reg)
        check("admin registers employee -> 201", r.status_code == 201)
        a_emp = r.json()["employee"]
        a_tok = r.json()["onboarding"]["token"]
        check("email normalized lower-case", a_emp["email"] == "asha@example.com")
        check("status invited with pending invitation", a_emp["status"] == "invited"
              and a_emp["invitation"]["state"] == "pending")
        check("token is single-use enrollment token", a_tok.startswith("syn_enr_")
              and r.json()["onboarding"]["single_use"] is True)
        check("onboarding has commands for all OS", set(r.json()["onboarding"]["commands"]) == {"linux", "macos", "windows"})
        check("no-store on token response", r.headers.get("cache-control") == "no-store")
        check("duplicate email -> 409", api.post("/api/employees", headers=A, json=reg).status_code == 409)
        rb = api.post("/api/employees", headers=A, json={**reg, "full_name": "Ben Test", "email": "ben@example.com",
                                                          "employee_code": ""})
        b_emp, b_tok = rb.json()["employee"], rb.json()["onboarding"]["token"]
        lst = api.get("/api/employees", headers=V).json()["employees"]
        check("viewer sees masked emails only", all("***@" in e["email"] for e in lst))
        check("no secrets in employee list", "syn_" not in json.dumps(lst))

        # ---------------- token exchange
        check("malformed token -> 401", gw.post("/ingest/v1/enroll", json=exchange_body("nope", "asha@example.com")).status_code == 401)
        m = gw.post("/ingest/v1/enroll", json=exchange_body(a_tok, "someone.else@example.com"))
        check("account identity mismatch -> 403", m.status_code == 403 and "does not match" in m.json()["detail"])
        check("org mismatch -> 403", gw.post("/ingest/v1/enroll", json=exchange_body(a_tok, "asha@example.com", org="org-other")).status_code == 403)
        check("no consent -> 400", gw.post("/ingest/v1/enroll", json=exchange_body(a_tok, "asha@example.com", consent=False)).status_code == 400)
        ex = gw.post("/ingest/v1/enroll", json=exchange_body(a_tok, "asha@example.com"))
        check("valid exchange -> credential issued", ex.status_code == 200 and ex.json()["credential"].startswith("syn_rep_"))
        a_cred = ex.json()["credential"]
        check("exchange response not cacheable", ex.headers.get("cache-control") == "no-store")
        check("token reuse from another computer -> 410 used",
              gw.post("/ingest/v1/enroll", json=exchange_body(a_tok, "asha@example.com", hostname="other-pc")).status_code == 410)
        # expiry
        store.db.execute("UPDATE invitations SET expires_at = ? WHERE employee_id = ?", (int(time.time()) - 1, b_emp["id"]))
        e = gw.post("/ingest/v1/enroll", json=exchange_body(b_tok, "ben@example.com"))
        check("expired token -> 410", e.status_code == 410 and "expired" in e.json()["detail"])
        regen = api.post(f"/api/employees/{b_emp['id']}/invitation", headers=A)
        check("regenerate invitation -> 201", regen.status_code == 201)
        b_tok2 = regen.json()["onboarding"]["token"]
        regen2 = api.post(f"/api/employees/{b_emp['id']}/invitation", headers=A)
        b_tok3 = regen2.json()["onboarding"]["token"]
        check("regeneration revokes previous token", gw.post("/ingest/v1/enroll", json=exchange_body(b_tok2, "ben@example.com")).status_code == 410)
        b_cred = gw.post("/ingest/v1/enroll", json=exchange_body(b_tok3, "ben@example.com")).json()["credential"]

        # ---------------- quota ingestion
        check("unauthorized quota -> 401", gw.post("/ingest/v1/quota", json=obs("asha@example.com")).status_code == 401)
        check("bogus bearer -> 401", gw.post("/ingest/v1/quota", headers=B("syn_rep_aaaaaaaaaaaaaaaaaaaa." + "x" * 43),
                                              json=obs("asha@example.com")).status_code == 401)
        check("admin key refused on gateway -> 403", gw.post("/ingest/v1/quota", headers=A, json=obs("asha@example.com")).status_code == 403)
        check("A reports own quota -> 201", gw.post("/ingest/v1/quota", headers=B(a_cred), json=obs("asha@example.com", 85, 40)).status_code == 201)
        check("A cannot report B's account -> 403", gw.post("/ingest/v1/quota", headers=B(a_cred), json=obs("ben@example.com")).status_code == 403)
        check("org mismatch in report -> 403", gw.post("/ingest/v1/quota", headers=B(a_cred), json=obs("asha@example.com", org="org-x")).status_code == 403)
        check("legacy path on gateway works -> 201", gw.post("/api/quota/observations", headers=B(b_cred), json=obs("ben@example.com", 10, 5)).status_code == 201)
        check("loopback API accepts bearer too -> 201", api.post("/api/quota/observations", headers=B(b_cred),
                                                                  json=obs("ben@example.com", 12, 6, observed=int(time.time()) + 1)).status_code == 201)
        settings.production = True
        check("unbound legacy key refused in production -> 403",
              api.post("/api/quota/observations", headers={"X-API-Key": "legacyopen"}, json=obs("x@example.com")).status_code == 403)
        check("bound legacy key still works -> 201",
              api.post("/api/quota/observations", headers={"X-API-Key": "legacybound"}, json=obs("legacy@example.com")).status_code == 201)
        settings.production = False

        # ---------------- OpenTelemetry via gateway
        check("OTel needs credential -> 401", gw.post("/ingest/v1/metrics", json=otlp("uuid-a", "asha@example.com")).status_code == 401)
        check("protobuf rejected -> 415", gw.post("/ingest/v1/metrics", headers={**B(a_cred), "Content-Type": "application/x-protobuf"},
                                                  content=b"\x00").status_code == 415)
        r = gw.post("/ingest/v1/metrics", headers=B(a_cred), json=otlp("uuid-a", "asha@example.com"))
        check("A OTel forwarded -> 200", r.status_code == 200 and len(collector_got) == 1)
        check("user.email scrubbed before collector", "user.email" not in json.dumps(collector_got[-1]))
        check("account UUID discovered and bound", store.get_employee(a_emp["id"])["account_uuid"] == "uuid-a")
        check("B cannot claim A's UUID -> 403", gw.post("/ingest/v1/metrics", headers=B(b_cred), json=otlp("uuid-a", "ben@example.com")).status_code == 403)
        check("OTel email mismatch -> 403", gw.post("/ingest/v1/metrics", headers=B(b_cred), json=otlp("uuid-b", "asha@example.com")).status_code == 403)
        check("A sending a different UUID -> 403", gw.post("/ingest/v1/metrics", headers=B(a_cred), json=otlp("uuid-zzz", "asha@example.com")).status_code == 403)
        check("OTel org mismatch -> 403", gw.post("/ingest/v1/metrics", headers=B(b_cred), json=otlp("uuid-b", "ben@example.com", org="org-x")).status_code == 403)
        n = len(collector_got)
        check("missing UUID filled from binding -> 200", gw.post("/ingest/v1/metrics", headers=B(a_cred), json=otlp(None, "")).status_code == 200
              and "uuid-a" in json.dumps(collector_got[n]))
        check("B binds own UUID", gw.post("/ingest/v1/metrics", headers=B(b_cred), json=otlp("uuid-b", "ben@example.com")).status_code == 200
              and store.get_employee(b_emp["id"])["account_uuid"] == "uuid-b")
        st = gw.get("/ingest/v1/status", headers=B(a_cred)).json()
        check("status shows quota and telemetry connected", st["last_quota_at"] and st["last_otel_at"] and st["account_uuid_bound"])
        check("rejection recorded on employee", store.get_employee(b_emp["id"])["last_rejection"])

        # ---------------- separation and views
        emps = {e["id"]: e for e in api.get("/api/employees", headers=A).json()["employees"]}
        ea, eb = emps[a_emp["id"]], emps[b_emp["id"]]
        check("A quota separate (85/40)", ea["quota"]["five_hour"]["percent_used"] == 85 and ea["quota"]["weekly"]["percent_used"] == 40)
        check("B quota separate (latest 12)", eb["quota"]["five_hour"]["percent_used"] == 12)
        check("A remaining computed", ea["quota"]["five_hour"]["percent_remaining"] == 15)
        check("A reporting state", ea["reporting"] == "reporting" and ea["telemetry_state"] == "recent")
        qa = api.get("/api/quota", headers=V).json()
        check("/api/quota joins enrollment", any(x["label"] == "Asha Test" and x["enrollment_status"] == "active" for x in qa["accounts"]))
        fl = api.get("/api/fleet", headers=V).json()
        check("fleet counts", fl["registered"] == 2 and fl["connected"] == 2 and fl["approaching_limits"] == 1)

        # ---------------- stale and missing
        rc = api.post("/api/employees", headers=A, json={**reg, "full_name": "Chen Test", "email": "chen@example.com",
                                                          "employee_code": "", "create_invitation": False})
        c_emp = rc.json()["employee"]
        check("registered without invite -> no onboarding", "onboarding" not in rc.json() and c_emp["status"] == "registered")
        ec = api.get(f"/api/employees/{c_emp['id']}", headers=V).json()
        check("missing quota is Unknown (null), not zero", ec["quota"]["five_hour"] is None and ec["quota"]["freshness"] == "none")
        old = int(time.time()) - 7200
        gw.post("/ingest/v1/quota", headers=B(b_cred), json=obs("ben@example.com", 30, 10, observed=old + 5, reset=old + 60))
        store.db.execute("DELETE FROM quota_reports WHERE email = 'ben@example.com' AND observed_at > ?", (old + 5,))
        store.db.execute("DELETE FROM quota_points WHERE email = 'ben@example.com' AND observed_at > ?", (old + 5,))
        store.db.execute("UPDATE employees SET last_quota_at = ? WHERE id = ?", (old + 5, b_emp["id"]))
        eb2 = api.get(f"/api/employees/{b_emp['id']}", headers=V).json()
        check("stale observation flagged", eb2["quota"]["freshness"] == "stale" and eb2["reporting"] == "stale")
        check("expired window withheld as Unknown", eb2["quota"]["five_hour"]["percent_used"] is None
              and eb2["quota"]["five_hour"]["state"] == "reset_since_observation")

        # ---------------- rotation, revocation, expiry
        rot = gw.post("/ingest/v1/rotate", headers=B(a_cred))
        a_cred2 = rot.json()["credential"]
        check("rotation issues new credential", rot.status_code == 200 and a_cred2 != a_cred)
        check("old credential valid during grace", gw.get("/ingest/v1/status", headers=B(a_cred)).status_code == 200)
        store.db.execute("UPDATE credentials SET revoked_at = ? WHERE id = ?", (int(time.time()) - 1, a_cred.split("_")[2].split(".")[0]))
        check("old credential refused after grace -> 401", gw.get("/ingest/v1/status", headers=B(a_cred)).status_code == 401)
        check("new credential works", gw.get("/ingest/v1/status", headers=B(a_cred2)).status_code == 200)
        store.db.execute("UPDATE credentials SET expires_at = ? WHERE id = ?", (int(time.time()) - 1, a_cred2.split("_")[2].split(".")[0]))
        check("expired credential -> 401", gw.get("/ingest/v1/status", headers=B(a_cred2)).status_code == 401)
        check("viewer cannot revoke -> 403", api.post(f"/api/employees/{b_emp['id']}/revoke", headers=V).status_code == 403)
        check("admin revoke -> 200", api.post(f"/api/employees/{b_emp['id']}/revoke", headers=A).json()["status"] == "revoked")
        check("revoked credential -> 401", gw.post("/ingest/v1/quota", headers=B(b_cred), json=obs("ben@example.com")).status_code == 401)
        check("revocation audited", any(x["action"] == "credential.revoke_all" for x in api.get("/api/audit", headers=A).json()["entries"]))

        # ---------------- history, trend, reset events
        now = int(time.time())
        for i, (p, rs) in enumerate([(40, now + 100), (70, now + 100), (5, now + 18100)]):
            store.add_quota_observation(obs("dana@example.com", p, 10, observed=now - 300 + i * 60, reset=rs), "test")
        api.post("/api/employees", headers=A, json={**reg, "full_name": "Dana Test", "email": "dana@example.com",
                                                     "employee_code": "", "create_invitation": False})
        d_id = next(e["id"] for e in api.get("/api/employees", headers=A).json()["employees"] if e["full_name"] == "Dana Test")
        h = api.get(f"/api/quota/history?employee_id={d_id}&hours=24", headers=V).json()
        check("history points stored", len(h["points"]) == 3)
        check("reset event detected", len(h["reset_events"]) == 1 and h["reset_events"][0]["percent_before"] == 70)
        t = api.get("/api/quota/trend?hours=24", headers=V).json()
        check("org trend has per-account aggregates", t["series"] and "Unused quota is not transferable" in t["note"])

        # ---------------- alerts
        cfg = AlertConfig()
        ev = alerts.evaluate(store, cfg)
        q5 = [e for e in ev if e["rule"] == "quota.five_hour"]
        check("85% fires the 80% threshold once", any("threshold 80%" in e["message"] for e in q5))
        check("alerts deduplicated on re-run", not [e for e in alerts.evaluate(store, cfg) if e["rule"].startswith("quota.")])
        store.add_quota_observation(obs("asha@example.com", 93, 40, observed=int(time.time()) + 2), "test")
        ev2 = alerts.evaluate(store, cfg)
        check("crossing 90% fires once more", sum(1 for e in ev2 if "threshold 90%" in e["message"]) == 1)
        msgs = alerts.compose(ev + ev2, cfg)
        check("aggregate delivery hides names", msgs and not any("Asha" in m["message"] for m in msgs))
        check("named alerts need private confirmation -> 400",
              api.put("/api/alerts/config", headers=A, json={**cfg.model_dump(), "channel": {"type": "ntfy", "url": "http://127.0.0.1:1/x", "detail": "named"}}).status_code == 400)
        future = int(time.time()) + 3 * 3600
        st_ev = alerts.evaluate(store, cfg, now=future)
        check("stale quota alert for enrolled employee", any(e["rule"] == "quota.stale" for e in st_ev))
        check("stale alert cooldown", not [e for e in alerts.evaluate(store, cfg, now=future + 60) if e["rule"] == "quota.stale"])
        got = []

        class H(BaseHTTPRequestHandler):
            def do_POST(self):
                got.append((self.headers.get("Title"), self.rfile.read(int(self.headers["Content-Length"])).decode()))
                self.send_response(200); self.end_headers()

            def log_message(self, *a):
                pass

        srv = HTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        url = f"http://127.0.0.1:{srv.server_address[1]}/synergia"
        put = api.put("/api/alerts/config", headers=A, json={**cfg.model_dump(), "channel": {"type": "ntfy", "url": url}})
        check("alert config saved", put.status_code == 200)
        check("test notification delivered", api.post("/api/alerts/test", headers=A).json()["result"] == "ntfy:ok" and got)
        store.add_quota_observation(obs("asha@example.com", 100, 40, observed=int(time.time()) + 3), "test")
        res = alerts.run_once(store)
        check("100% alert delivered via ntfy, aggregate text", res["delivered"] >= 1 and not any("Asha" in b for _, b in got))
        srv.shutdown()
        check("alert events listed for viewers", api.get("/api/alerts", headers=V).json()["events"])

        # ---------------- onboarding script & public files
        rd = api.post("/api/employees", headers=A, json={**reg, "full_name": "Eve Test", "email": "eve@example.com",
                                                          "employee_code": "", "os": "windows"})
        e_tok = rd.json()["onboarding"]["token"]
        sc = api.post("/api/onboarding/script", headers=A, json={"os": "windows", "token": e_tok}).json()
        check("personalised Windows script embeds token and checksum", e_tok in sc["script"] and "__SYNERGIA_TOKEN__" not in sc["script"] and "__SYNERGIA_AGENT_SHA256__" not in sc["script"])
        check("script render needs admin", api.post("/api/onboarding/script", headers=V, json={"os": "linux", "token": e_tok}).status_code == 403)
        pub = gw.get("/ingest/v1/install.sh").text
        check("public installer has no token", "syn_enr_" not in pub and "__SYNERGIA_SERVER__" not in pub)
        ag = gw.get("/ingest/v1/agent.py")
        check("agent served with checksum", ag.status_code == 200 and len(ag.headers["x-content-sha256"]) == 64)
        check("gateway exposes no data API", gw.get("/api/employees", headers=A).status_code == 404
              and gw.get("/docs").status_code == 404)

        # ---------------- offboarding
        off = api.delete(f"/api/employees/{d_id}?purge_history=true", headers=A)
        check("offboard with purge", off.status_code == 200 and not store.quota_history("dana@example.com"))
        check("re-register after offboarding -> 201", api.post("/api/employees", headers=A, json={
            **reg, "full_name": "Dana Test", "email": "dana@example.com", "employee_code": "", "create_invitation": False}).status_code == 201)

        # ---------------- telemetry health & rate limits & legacy API
        th = api.get("/api/telemetry/health", headers=V).json()
        check("telemetry health degrades gracefully", th["database"] is True and th["gateway"] is False)
        codes = [gw.post("/ingest/v1/enroll", json=exchange_body("syn_enr_" + "a" * 20 + "." + "b" * 43, "x@example.com")).status_code
                 for _ in range(12)]
        check("enrollment endpoint rate limited -> 429", 429 in codes)
        check("legacy /api/users still lists mapped accounts", any(u["account_uuid"] == "uuid-a" for u in api.get("/api/users", headers=V).json()["users"]))

    # ---------------- onboarding: preflight, safe retry, progress, readiness, network diagnostics
    from app import gateway as gwmod
    from app.security import limiter as _lim
    _lim._hits.clear()  # earlier blocks used up this minute's enrollment attempts
    with TestClient(api_app) as api, TestClient(as_client(gw_app, "127.0.0.1")) as gw:
        ADM = {"X-API-Key": "adminkey"}
        r = api.post("/api/employees", headers=ADM, json={"full_name": "Retry Test", "email": "retry@example.com",
                                                          "team": "QA", "os": "windows"})
        rid, rtok = r.json()["employee"]["id"], r.json()["onboarding"]["token"]
        check("readiness: progress starts empty", api.get(f"/api/employees/{rid}", headers=ADM).json()["invitation"]["last_seen_at"] is None)
        d = api.post("/api/onboarding/script", headers=ADM, json={"os": "windows", "token": rtok})
        check("script download recorded", d.status_code == 200 and
              api.get(f"/api/employees/{rid}", headers=ADM).json()["invitation"]["downloaded_at"])
        pf = gw.post("/ingest/v1/preflight", json={"token": rtok, "host": {"hostname": "pc-1"}})
        check("preflight: valid invitation, not consumed", pf.status_code == 200 and pf.json()["invitation"] == "valid"
              and store.redeem_invitation(rtok)[0] is not None)
        check("preflight: progress shows the computer reached the server",
              api.get(f"/api/employees/{rid}", headers=ADM).json()["invitation"]["last_seen_at"])
        wrong = gw.post("/ingest/v1/preflight", json={"token": rtok, "email": "other@example.com", "host": {"hostname": "pc-1"}})
        check("preflight: wrong Claude account caught before the disclosure",
              wrong.status_code == 403 and "other@example.com" in wrong.json()["detail"])
        check("preflight: right account passes",
              gw.post("/ingest/v1/preflight", json={"token": rtok, "email": "retry@example.com"}).status_code == 200)
        check("preflight without token: connectivity only", gw.post("/ingest/v1/preflight", json={}).json()["gateway"] == "ok")
        check("preflight: bad token -> 401", gw.post("/ingest/v1/preflight", json={"token": "syn_enr_x.y"}).status_code == 401)
        bad = gw.post("/ingest/v1/enroll", json=exchange_body(rtok, "someone.else@example.com", hostname="pc-1"))
        emp_r = api.get(f"/api/employees/{rid}", headers=ADM).json()
        check("refused attempt shown to admin", bad.status_code == 403 and emp_r["invitation"]["last_error"] == "email_mismatch")
        _lim._hits.clear()
        e1 = gw.post("/ingest/v1/enroll", json=exchange_body(rtok, "retry@example.com", hostname="pc-1"))
        check("enroll ok", e1.status_code == 200)
        c1 = e1.json()["credential"]
        pf2 = gw.post("/ingest/v1/preflight", json={"token": rtok, "host": {"hostname": "pc-1"}})
        check("preflight after use, same computer: resumable", pf2.status_code == 200 and pf2.json()["invitation"] == "retry")
        check("preflight after use, other computer: 410",
              gw.post("/ingest/v1/preflight", json={"token": rtok, "host": {"hostname": "pc-2"}}).status_code == 410)
        e2 = gw.post("/ingest/v1/enroll", json=exchange_body(rtok, "retry@example.com", hostname="pc-1"))
        check("lost response: same computer retries and gets a fresh credential",
              e2.status_code == 200 and e2.json()["credential"] != c1)
        check("earlier (undelivered) credential revoked",
              gw.get("/ingest/v1/status", headers={"Authorization": f"Bearer {c1}"}).status_code == 401 and
              gw.get("/ingest/v1/status", headers={"Authorization": f"Bearer {e2.json()['credential']}"}).status_code == 200)
        check("retry still checks identity",
              gw.post("/ingest/v1/enroll", json=exchange_body(rtok, "x@example.com", hostname="pc-1")).status_code == 403)
        check("retry audited", any(e["action"] == "enroll.retry_reissued" for e in store.audit_entries(50, target=rid)))
        inv = store.find_invitation(rtok)
        store.db.execute("UPDATE invitations SET used_at = ? WHERE id = ?", (inv["used_at"] - 3600, inv["id"]))
        check("retry window expires (15 min)",
              gw.post("/ingest/v1/enroll", json=exchange_body(rtok, "retry@example.com", hostname="pc-1")).status_code == 410)

        saved_nets = gwmod.ALLOWED_NETS
        gwmod.ALLOWED_NETS = gwmod._parse_cidrs("192.168.20.0/24,192.168.70.0/24")
        gwmod._refused_at.clear(); gwmod._seen_at.clear()
        with TestClient(as_client(gw_app, "192.168.20.57")) as s20, TestClient(as_client(gw_app, "192.168.70.77")) as s70, \
                TestClient(as_client(gw_app, "10.20.30.40")) as outside:
            check("office subnet 192.168.20.0/24 accepted", s20.post("/ingest/v1/preflight", json={}).json()["network"] == "192.168.20.0/24")
            check("office subnet 192.168.70.0/24 accepted", s70.post("/ingest/v1/preflight", json={}).json()["network"] == "192.168.70.0/24")
            ro = outside.post("/ingest/v1/preflight", json={})
            check("outside network: 403 with the employee's address and approved networks",
                  ro.status_code == 403 and "10.20.30.40" in ro.json()["detail"] and "192.168.20.0/24" in ro.json()["detail"]
                  and ro.json()["code"] == "network_not_approved")
            outside.post("/ingest/v1/preflight", json={})
        refused = store.audit_entries(10, action="gateway.network_refused", since=0)
        check("refusal audited once (throttled)", len([e for e in refused if e["detail"].get("ip") == "10.20.30.40"]) == 1)
        seen = store.kv_get("gateway_seen", {})
        check("office connections recorded per network", set(seen) == {"192.168.20.0/24", "192.168.70.0/24"})
        gwmod.ALLOWED_NETS = saved_nets

        settings.gateway_allowed_cidrs = ["192.168.20.0/24", "192.168.70.0/24"]
        state_path = os.path.join(TMP, "provision-state.json")
        settings.provision_state_file = state_path
        rd = api.get("/api/onboarding/readiness", headers=ADM).json()
        checks_by = {c["id"]: c for c in rd["checks"]}
        check("readiness: firewall not provisioned -> not ready with action",
              checks_by["firewall"]["status"] == "fail" and "provision-server.sh" in checks_by["firewall"]["action"] and not rd["ready"])
        check("readiness: networks ok, activity per network",
              checks_by["networks"]["status"] == "ok" and all(n["last_seen_at"] for n in rd["networks"]))
        check("readiness: refusals listed for admin", any(x["ip"] == "10.20.30.40" for x in rd["recent_refusals"]))
        json.dump({"firewall": {"status": "applied", "networks": ["192.168.20.0/24", "192.168.70.0/24"], "port": 8443,
                                "at": int(time.time())}}, open(state_path, "w"))
        checks_by = {c["id"]: c for c in api.get("/api/onboarding/readiness", headers=ADM).json()["checks"]}
        check("readiness: provisioned firewall recognised", checks_by["firewall"]["status"] == "ok")
        rv = api.get("/api/onboarding/readiness", headers={"X-API-Key": "viewerkey"}).json()
        check("readiness: viewers see no addresses", rv["recent_refusals"] == [] and all(n["last_seen_ip"] is None for n in rv["networks"]))
        settings.gateway_allowed_cidrs = ["0.0.0.0/0"]
        checks_by = {c["id"]: c for c in api.get("/api/onboarding/readiness", headers=ADM).json()["checks"]}
        check("readiness: unrestricted network rejected", checks_by["networks"]["status"] == "fail")
        settings.gateway_allowed_cidrs = []

    # ---------------- schema upgrade v1 -> v2
    d3 = tempfile.mkdtemp(prefix="synergia-v1-")
    import sqlite3
    con = sqlite3.connect(f"{d3}/v1.db")
    con.executescript("""CREATE TABLE schema_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
        INSERT INTO schema_meta VALUES ('version', '1');
        CREATE TABLE invitations (id TEXT PRIMARY KEY, employee_id TEXT NOT NULL, token_hash TEXT NOT NULL,
            created_at BIGINT NOT NULL, expires_at BIGINT NOT NULL, used_at BIGINT, revoked_at BIGINT,
            created_by TEXT NOT NULL DEFAULT '');
        INSERT INTO invitations VALUES ('inv_old', 'emp_old', 'h', 1, 2, NULL, NULL, 'x');""")
    con.commit(); con.close()
    s4 = Store(__import__("pathlib").Path(d3), f"sqlite:///{d3}/v1.db")
    check("schema v1 database upgraded in place",
          s4.db.one("SELECT value FROM schema_meta WHERE key = 'version'")["value"] == "2"
          and s4.db.one("SELECT last_seen_ip, downloaded_at FROM invitations WHERE id = 'inv_old'")["last_seen_ip"] == "")
    shutil.rmtree(d3, ignore_errors=True)

    # ---------------- JSON store migration
    d2 = tempfile.mkdtemp(prefix="synergia-mig-")
    json.dump([{"account_uuid": "legacy-uuid", "label": "Old User", "team": "Ops", "email": "old@example.com"}],
              open(f"{d2}/users.json", "w"))
    json.dump([{"name": "dev-pool-01", "ssh_alias": "dev-pool", "owner": "Shared", "team": "Ops", "notes": ""}],
              open(f"{d2}/resources.json", "w"))
    json.dump({"old@example.com": {"latest": obs("old@example.com", 33), "history": []}}, open(f"{d2}/quota.json", "w"))
    s2 = Store(__import__("pathlib").Path(d2), f"sqlite:///{d2}/m.db")
    check("JSON users migrated", s2.user_map().get("legacy-uuid", {}).get("label") == "Old User")
    check("JSON resources migrated (SSH alias kept)", s2.list_resources()[0]["ssh_alias"] == "dev-pool")
    check("JSON quota migrated", "old@example.com" in s2.quota_entries())
    s3 = Store(__import__("pathlib").Path(d2), f"sqlite:///{d2}/m.db")
    check("migration runs once (idempotent)", len(s3.list_users()) == 1)
    shutil.rmtree(d2, ignore_errors=True)

    # ---------------- gateway bind policy
    from app import gateway
    check("loopback detection", gateway._is_loopback("127.0.0.1") and not gateway._is_loopback("192.168.70.32"))
    os.environ["SYNERGIA_GATEWAY_HOST"] = "192.168.70.32"
    check("non-loopback bind without TLS refused", gateway.main() == 2)
    os.environ.pop("SYNERGIA_GATEWAY_HOST")
    check("TLS listener without certificate refused",
          _raises(lambda: gateway._listeners({"SYNERGIA_GATEWAY_TLS_HOST": "192.168.70.32"})))
    cert_dir = tempfile.mkdtemp(prefix="synergia-cert-")
    open(f"{cert_dir}/c.pem", "w").write("x"); open(f"{cert_dir}/k.pem", "w").write("x")
    tls_env = {"SYNERGIA_GATEWAY_TLS_HOST": "192.168.70.32", "SYNERGIA_GATEWAY_TLS_CERT": f"{cert_dir}/c.pem",
               "SYNERGIA_GATEWAY_TLS_KEY": f"{cert_dir}/k.pem"}
    saved_nets = gateway.ALLOWED_NETS
    gateway.ALLOWED_NETS = []
    check("LAN listener refused without approved networks", _raises(lambda: gateway._listeners(tls_env)))
    gateway.ALLOWED_NETS = gateway._parse_cidrs("192.168.70.0/24")
    specs = gateway._listeners(tls_env)
    check("loopback HTTP + LAN HTTPS listeners",
          [(x["host"], bool(x.get("ssl_certfile"))) for x in specs] == [("127.0.0.1", False), ("192.168.70.32", True)])
    with TestClient(as_client(gw_app, "192.168.70.41")) as lan, TestClient(as_client(gw_app, "10.9.8.7")) as other, \
            TestClient(as_client(gw_app, "testclient")) as odd:
        check("approved office network reaches gateway", lan.get("/healthz").status_code == 200)
        check("other network refused", other.get("/healthz").status_code == 403)
        check("non-IP client refused", odd.get("/healthz").status_code == 403)
        check("admin API not served by gateway (LAN)", lan.get("/api/employees").status_code == 404)
    gateway.ALLOWED_NETS = saved_nets
    shutil.rmtree(cert_dir, ignore_errors=True)

    print(f"\nAll {ok} checks passed.")


def _raises(fn):
    try:
        fn()
    except ValueError:
        return True
    return False


if __name__ == "__main__":
    try:
        run()
    finally:
        shutil.rmtree(TMP, ignore_errors=True)
