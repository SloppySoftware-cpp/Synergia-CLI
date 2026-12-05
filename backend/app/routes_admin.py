"""Employee registration, onboarding, credentials, telemetry health, quota history, alerts.

Admin endpoints change state and are audited. Viewer endpoints are read-only.
Enrollment tokens are returned once, at creation; reporter credentials are
never returned by this API at all (they are issued only to the employee's
machine through the gateway's token exchange).
"""
import asyncio
import ipaddress
import json
import ssl
import time

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse

from . import alerts, onboarding
from .auth import client_ip, require_role
from .config import settings
from .models import AlertConfig, EmployeeCreate, EmployeeUpdate
from .runtime import store
from .security import limiter

router = APIRouter()
viewer = Depends(require_role("viewer"))
admin = Depends(require_role("admin"))
NO_STORE = {"Cache-Control": "no-store"}


def _limit_admin(who: dict):
    if not limiter.allow(f"admin-write:{who['actor']}", 60):
        raise HTTPException(status_code=429, detail="Too many changes; slow down.")


def _mask(email: str | None) -> str:
    if not email:
        return ""
    local, _, domain = email.partition("@")
    return f"{local[:2]}***@{domain}"


def _quota_summary(entry: dict | None, now: int) -> dict:
    """Session and weekly limits for one account, with stale/reset handling."""
    out = {"observed_at": None, "freshness": "none", "five_hour": None, "weekly": None}
    if not entry:
        return out
    latest = entry.get("latest") or {}
    observed = latest.get("observed_at")
    fresh = isinstance(observed, int) and now - observed <= settings.quota_stale_seconds
    out["observed_at"] = observed
    out["freshness"] = "fresh" if fresh else "stale"
    for lim in latest.get("limits") or []:
        slot = "five_hour" if lim.get("kind") == "session" else (
            "weekly" if lim.get("kind") == "weekly_all" else None)
        if not slot:
            continue
        reset = lim.get("resets_at")
        if isinstance(reset, int) and reset <= now:
            state, used = "reset_since_observation", None
        else:
            state, used = ("current" if fresh else "stale"), lim.get("percent")
        out[slot] = {"percent_used": used,
                     "percent_remaining": None if used is None else round(100 - used, 1),
                     "last_reported_percent": lim.get("percent"),
                     "resets_at": reset, "state": state}
    return out


def _employee_view(emp: dict, role: str, quota_by_email: dict, now: int) -> dict:
    inv = store.latest_invitation(emp["id"])
    cred = store.active_credential(emp["id"])
    invitation = None
    if inv:
        inv_state = ("used" if inv["used_at"] else "revoked" if inv["revoked_at"]
                     else "expired" if inv["expires_at"] <= now else "pending")
        invitation = {"state": inv_state, "created_at": inv["created_at"], "expires_at": inv["expires_at"],
                      "downloaded_at": inv.get("downloaded_at"), "last_seen_at": inv.get("last_seen_at"),
                      "last_error": inv.get("last_error") or None, "last_error_at": inv.get("last_error_at"),
                      "used_at": inv.get("used_at")}
        if role == "admin":
            invitation["last_seen_ip"] = inv.get("last_seen_ip") or None
    stale_s = settings.quota_stale_seconds
    last_q, last_o = emp.get("last_quota_at"), emp.get("last_otel_at")
    quota_state = "never" if not last_q else ("fresh" if now - last_q <= stale_s else "stale")
    telemetry_state = "never" if not last_o else ("recent" if now - last_o <= 86400 else "idle")
    reports = [t for t in (last_q, last_o) if t]
    if emp["status"] in ("revoked", "offboarded"):
        reporting = emp["status"]
    elif emp["status"] == "mapped":
        reporting = "telemetry_only"
    elif not cred:
        reporting = "not_enrolled"
    elif quota_state == "fresh":
        reporting = "reporting"
    elif quota_state == "stale":
        reporting = "stale"
    else:
        reporting = "waiting_first_report"
    return {
        "id": emp["id"],
        "full_name": emp["full_name"],
        "email": emp["email"] if role == "admin" else _mask(emp["email"]),
        "employee_code": (emp["employee_code"] or "") if role == "admin" else "",
        "team": emp["team"],
        "subscription_type": emp["subscription_type"],
        "os": emp["os"],
        "hostname": emp["hostname"] if role == "admin" else "",
        "consent_status": emp["consent_status"],
        "consent_at": emp["consent_at"],
        "account_uuid": emp["account_uuid"],
        "status": emp["status"],
        "source": emp["source"],
        "created_at": emp["created_at"],
        "invitation": invitation,
        "credential": {"expires_at": cred["expires_at"], "last_used_at": cred["last_used_at"]} if cred else None,
        "last_quota_at": last_q,
        "last_otel_at": last_o,
        "last_report_at": max(reports) if reports else None,
        "quota_state": quota_state,
        "telemetry_state": telemetry_state,
        "reporting": reporting,
        "last_rejection_at": emp.get("last_rejection_at"),
        "last_rejection": emp.get("last_rejection") if role == "admin" else (
            "rejected" if emp.get("last_rejection") else None),
        "quota": _quota_summary(quota_by_email.get(emp["email"] or ""), now),
    }


def _onboarding_package(emp: dict, token: str, expires_at: int) -> dict:
    return {
        "token": token,
        "token_expires_at": expires_at,
        "single_use": True,
        "server": settings.public_ingest_url,
        "network_mode": "ssh_tunnel_pilot" if onboarding.tunnel_mode() else "https_gateway",
        "tunnel_command": onboarding.tunnel_command(),
        "server_certificate_sha256": onboarding.trust_sha256(),
        "setup_files": {"windows": onboarding.WINDOWS_SETUP_NAME, "macos": onboarding.POSIX_SETUP_NAME,
                        "linux": onboarding.POSIX_SETUP_NAME},
        "commands": onboarding.commands(token=token),
        "instructions": {os_: onboarding.instructions(os_) for os_ in ("windows", "macos", "linux")},
        "recommended_os": emp.get("os") or "linux",
        "disclosure_version": onboarding.DISCLOSURE_VERSION,
    }


# ---------------------------------------------------------------- employees
@router.get("/api/employees")
async def list_employees(who=viewer, include_offboarded: bool = Query(False)):
    now = int(time.time())
    quota_by_email = store.quota_entries()
    rows = [_employee_view(e, who["role"], quota_by_email, now)
            for e in store.list_employees(include_offboarded)]
    return {"employees": rows, "count": len(rows), "stale_after_seconds": settings.quota_stale_seconds}


@router.get("/api/employees/{emp_id}")
async def get_employee(emp_id: str, who=viewer):
    emp = store.get_employee(emp_id)
    if not emp:
        raise HTTPException(status_code=404, detail="Unknown employee.")
    return _employee_view(emp, who["role"], store.quota_entries(), int(time.time()))


@router.post("/api/employees", status_code=201)
async def register_employee(body: EmployeeCreate, request: Request, who=admin):
    _limit_admin(who)
    if store.employee_by_email(body.email):
        raise HTTPException(status_code=409, detail="An employee with this email is already registered.")
    if body.account_uuid and store.employee_by_uuid(body.account_uuid):
        raise HTTPException(status_code=409, detail="This account UUID is already mapped to an employee.")
    emp = store.create_employee({**body.model_dump(), "source": "registration"}, who["actor"])
    out = {"employee": _employee_view(emp, "admin", {}, int(time.time()))}
    if body.create_invitation:
        token, inv = store.create_invitation(emp["id"], settings.invite_ttl_hours, who["actor"])
        out["onboarding"] = _onboarding_package(emp, token, inv["expires_at"])
        out["employee"] = _employee_view(store.get_employee(emp["id"]), "admin", {}, int(time.time()))
    return JSONResponse(status_code=201, content=out, headers=NO_STORE)


@router.patch("/api/employees/{emp_id}")
async def update_employee(emp_id: str, body: EmployeeUpdate, who=admin):
    _limit_admin(who)
    emp = store.get_employee(emp_id)
    if not emp or emp["status"] == "offboarded":
        raise HTTPException(status_code=404, detail="Unknown employee.")
    changes = body.model_dump(exclude_none=True)
    if changes.get("account_uuid"):
        other = store.employee_by_uuid(changes["account_uuid"])
        if other and other["id"] != emp_id:
            raise HTTPException(status_code=409, detail="This account UUID is already mapped to another employee.")
    emp = store.update_employee(emp_id, changes, who["actor"])
    return _employee_view(emp, "admin", store.quota_entries(), int(time.time()))


@router.post("/api/employees/{emp_id}/invitation", status_code=201)
async def regenerate_invitation(emp_id: str, who=admin):
    _limit_admin(who)
    emp = store.get_employee(emp_id)
    if not emp or emp["status"] == "offboarded":
        raise HTTPException(status_code=404, detail="Unknown employee.")
    if not emp["email"]:
        raise HTTPException(status_code=400, detail="Add the employee's work email before inviting.")
    token, inv = store.create_invitation(emp_id, settings.invite_ttl_hours, who["actor"])
    return JSONResponse(status_code=201, headers=NO_STORE,
                        content={"onboarding": _onboarding_package(emp, token, inv["expires_at"])})


@router.post("/api/employees/{emp_id}/revoke")
async def revoke_employee(emp_id: str, who=admin):
    _limit_admin(who)
    emp = store.get_employee(emp_id)
    if not emp or emp["status"] == "offboarded":
        raise HTTPException(status_code=404, detail="Unknown employee.")
    n = store.revoke_credentials(emp_id, who["actor"], "revoked by administrator")
    return {"revoked_credentials": n, "status": "revoked"}


@router.delete("/api/employees/{emp_id}")
async def offboard_employee(emp_id: str, who=admin, purge_history: bool = Query(False)):
    _limit_admin(who)
    emp = store.offboard_employee(emp_id, who["actor"], purge_history)
    if not emp:
        raise HTTPException(status_code=404, detail="Unknown employee.")
    return {"offboarded": emp_id, "purged_history": purge_history}


@router.get("/api/employees/{emp_id}/audit")
async def employee_audit(emp_id: str, _=admin):
    return {"entries": store.audit_entries(200, target=emp_id)}


@router.post("/api/onboarding/script")
async def onboarding_script(request: Request, who=admin):
    """Render a personalised installer. The caller supplies the token it was given."""
    body = await request.json()
    os_name = str(body.get("os", "")).lower()
    token = str(body.get("token", ""))
    if os_name not in onboarding.INSTALLERS:
        raise HTTPException(status_code=400, detail="os must be windows, macos or linux.")
    inv, reason = store.redeem_invitation(token)
    if not inv:
        raise HTTPException(status_code=400, detail=f"Token not usable ({reason}); regenerate the invitation.")
    name, script = onboarding.render_package(os_name, token=token)
    store.note_invitation(inv["id"], downloaded=True)
    store.audit(who["actor"], "onboarding.script_rendered", inv["employee_id"], {"os": os_name})
    return JSONResponse(headers=NO_STORE, content={"filename": name, "script": script})


def _cert_info(path: str) -> dict | None:
    try:
        d = ssl._ssl._test_decode_cert(path)  # noqa: SLF001  (stdlib, no extra dependency)
    except (OSError, ssl.SSLError, ValueError):
        return None
    exp = int(ssl.cert_time_to_seconds(d["notAfter"]))
    sans = [f"{k}:{v}" for k, v in d.get("subjectAltName", ())]
    return {"expires_at": exp, "days_left": (exp - int(time.time())) // 86400, "names": sans,
            "sha256": onboarding.trust_sha256()}


def _check(cid: str, label: str, status: str, detail: str, action: str = "") -> dict:
    return {"id": cid, "label": label, "status": status, "detail": detail, "action": action}


@router.get("/api/onboarding/readiness")
async def onboarding_readiness(who=viewer):
    """Is the server ready for employees to run their setup file? Everything an admin needs, no commands."""
    now = int(time.time())
    url = settings.public_ingest_url
    checks = []
    tunnel = onboarding.tunnel_mode()
    provision_cmd = "Run deploy/provision-server.sh once on the server (asks for the sudo password)."

    # 1. HTTPS gateway answers with the certificate employees will pin
    if tunnel:
        checks.append(_check("gateway", "Secure gateway", "fail",
                             f"Employees would need an SSH tunnel ({url}).", provision_cmd))
    else:
        try:
            verify = ssl.create_default_context(cafile=settings.ingest_trust_file) if settings.ingest_trust_file else True
            async with httpx.AsyncClient(timeout=4, verify=verify) as c:
                r = await c.get(url + "/healthz")
            ok = r.status_code == 200
            checks.append(_check("gateway", "Secure gateway", "ok" if ok else "fail",
                                 f"{url} answers over HTTPS with the pinned certificate." if ok else
                                 f"{url} answered HTTP {r.status_code}.",
                                 "" if ok else "Restart the gateway: systemctl --user restart synergia-gateway"))
        except (httpx.HTTPError, ssl.SSLError, OSError) as exc:
            checks.append(_check("gateway", "Secure gateway", "fail", f"{url} is not reachable from the server "
                                 f"({type(exc).__name__}).", "Check: systemctl --user status synergia-gateway"))

    # 2. Certificate
    cert = _cert_info(settings.ingest_trust_file) if settings.ingest_trust_file else None
    if settings.ingest_trust_file and not cert:
        checks.append(_check("certificate", "Server certificate", "fail", "The pinned certificate cannot be read.",
                             provision_cmd))
    elif cert:
        st = "fail" if cert["days_left"] < 0 else "warn" if cert["days_left"] < 30 else "ok"
        checks.append(_check("certificate", "Server certificate", st,
                             f"Pinned in every setup file; valid {max(cert['days_left'], 0)} more days "
                             f"({', '.join(cert['names'])}).",
                             "" if st == "ok" else "Renew: deploy/tls/make-gateway-cert.sh --ip 192.168.70.32 "
                             "--force, then send enrolled employees a new setup file."))
    elif not tunnel:
        checks.append(_check("certificate", "Server certificate", "ok",
                             "Issued by a CA that employee computers already trust (no pin needed)."))

    # 3. Approved office networks
    nets, bad = [], []
    for c in settings.gateway_allowed_cidrs:
        try:
            n = ipaddress.ip_network(c, strict=False)
            (nets if n.is_private and n.prefixlen >= 16 else bad).append(n)
        except ValueError:
            bad.append(c)
    if not nets or bad:
        checks.append(_check("networks", "Approved office networks", "fail",
                             "No approved networks configured." if not nets else
                             f"Rejected entries (must be private, /16 or smaller): {', '.join(map(str, bad))}.",
                             provision_cmd))
    else:
        checks.append(_check("networks", "Approved office networks", "ok",
                             f"Any computer on {', '.join(map(str, nets))} can enroll. No per-employee setup."))

    # 4. Firewall, as recorded by the provisioning script (the API cannot read firewall rules itself)
    state = {}
    try:
        with open(settings.provision_state_file, encoding="utf-8") as f:
            state = json.load(f)
    except (OSError, ValueError):
        pass
    fw = state.get("firewall") or {}
    opened = set(fw.get("networks") or [])
    missing = [str(n) for n in nets if str(n) not in opened]
    if fw.get("status") in ("applied", "inactive") and not missing:
        checks.append(_check("firewall", "Server firewall", "ok" if fw["status"] == "applied" else "warn",
                             f"Port {fw.get('port', 8443)} open to the approved networks only "
                             f"(provisioned {time.strftime('%Y-%m-%d %H:%M', time.localtime(fw.get('at', 0)))})."
                             if fw["status"] == "applied" else
                             "The firewall (ufw) is inactive, so nothing blocks the port; the gateway's own "
                             "network check still applies."))
    else:
        checks.append(_check("firewall", "Server firewall", "fail",
                             "Not opened yet for: " + ", ".join(missing or [str(n) for n in nets]) + ".",
                             provision_cmd))

    # 5. Evidence: real connections from office networks
    seen = store.kv_get("gateway_seen", {}) or {}
    networks = [{"cidr": str(n), "last_seen_at": (seen.get(str(n)) or {}).get("at"),
                 "last_seen_ip": (seen.get(str(n)) or {}).get("ip") if who["role"] == "admin" else None}
                for n in nets]
    reached = [x for x in networks if x["last_seen_at"]]
    checks.append(_check("activity", "Connections from office computers",
                         "ok" if reached else "unknown",
                         ("Reached the gateway from " + ", ".join(x["cidr"] for x in reached) + ".") if reached else
                         "No office computer has connected yet. The first employee's setup will confirm it."))

    refusals = []
    if who["role"] == "admin":
        for e in store.audit_entries(20, action="gateway.network_refused", since=now - 7 * 86400):
            refusals.append({"ip": (e.get("detail") or {}).get("ip") or e.get("ip"), "at": e["at"]})
    required = {"gateway", "certificate", "networks", "firewall"}
    ready = all(c["status"] in ("ok", "warn") for c in checks if c["id"] in required)
    return {"ready": ready, "gateway_url": url, "checks": checks, "networks": networks, "certificate": cert,
            "provisioned_at": state.get("provisioned_at"), "recent_refusals": refusals, "as_of": now}


@router.get("/api/audit")
async def audit_log(_=admin, limit: int = Query(200, ge=1, le=1000)):
    return {"entries": store.audit_entries(limit)}


# ---------------------------------------------------------------- fleet / health
@router.get("/api/fleet")
async def fleet(_=viewer):
    now = int(time.time())
    quota_by_email = store.quota_entries()
    views = [_employee_view(e, "viewer", quota_by_email, now) for e in store.list_employees()]
    enrolled = [v for v in views if v["status"] != "mapped"]

    def near(v):
        vals = [(v["quota"].get(k) or {}).get("percent_used") for k in ("five_hour", "weekly")]
        return any(x is not None and x >= 80 for x in vals)

    return {
        "registered": len(enrolled),
        "connected": sum(1 for v in enrolled if v["status"] == "active" and v["last_report_at"]),
        "recently_reporting": sum(1 for v in enrolled if v["reporting"] == "reporting"),
        "stale_or_offline": sum(1 for v in enrolled if v["reporting"] in ("stale", "waiting_first_report")),
        "pending_enrollment": sum(1 for v in enrolled if v["status"] in ("registered", "invited")),
        "revoked": sum(1 for v in enrolled if v["status"] == "revoked"),
        "approaching_limits": sum(1 for v in enrolled if near(v)),
        "telemetry_only_mappings": len(views) - len(enrolled),
        "as_of": now,
    }


@router.get("/api/telemetry/health")
async def telemetry_health(request: Request, _=viewer):
    prom = request.app.state.prom
    out = {"database": store.db.ping(), "database_kind": store.db.kind,
           "prometheus": await prom.healthy(), "collector_scrape_up": None, "gateway": None,
           "gateway_url_for_clients": settings.public_ingest_url}
    try:
        res = await prom.query('up{job="otel-collector"}')
        out["collector_scrape_up"] = bool(res and float(res[0]["value"][1]) == 1)
    except Exception:
        pass
    try:
        async with httpx.AsyncClient(timeout=3) as c:
            r = await c.get(settings.gateway_internal_url + "/healthz")
            out["gateway"] = r.status_code == 200
    except httpx.HTTPError:
        out["gateway"] = False
    now = int(time.time())
    out["accounts"] = [{"id": e["id"], "full_name": e["full_name"], "last_otel_at": e["last_otel_at"],
                        "last_quota_at": e["last_quota_at"], "status": e["status"]}
                       for e in store.list_employees() if e["status"] in ("active", "revoked")]
    out["time"] = now
    return out


# ---------------------------------------------------------------- quota history
def _reset_events(points: list[dict]) -> list[dict]:
    """Detect resets: a limit's reset time moved forward between observations."""
    events, prev = [], {}
    for p in points:
        for lim in p["limits"]:
            k = lim["kind"]
            before = prev.get(k)
            if before and lim.get("resets_at") and before.get("resets_at") and \
                    lim["resets_at"] > before["resets_at"]:
                events.append({"kind": k, "reset_at": before["resets_at"], "observed_at": p["observed_at"],
                               "percent_before": before["percent"], "percent_after": lim["percent"]})
            prev[k] = lim
    return events


@router.get("/api/quota/history")
async def quota_history(_=viewer, employee_id: str = Query(...), hours: int = Query(168, ge=1, le=24 * 400)):
    emp = store.get_employee(employee_id)
    if not emp or not emp["email"]:
        raise HTTPException(status_code=404, detail="Unknown employee or no account email.")
    since = int(time.time()) - hours * 3600
    points = store.quota_history(emp["email"], since=since)
    return {"basis": "actual_subscription_quota", "employee_id": employee_id, "hours": hours,
            "points": points, "reset_events": _reset_events(points),
            "retention_days": settings.quota_retention_days}


@router.get("/api/quota/trend")
async def quota_trend(_=viewer, hours: int = Query(168, ge=1, le=24 * 400)):
    """Org-wide hourly view of ACTUAL quota percentages (not consumption).

    Each account contributes its last observation in each hour. No pooling:
    unused quota of one account cannot be used by another.
    """
    since = int(time.time()) - hours * 3600
    buckets: dict[int, dict[str, dict[str, float]]] = {}
    for r in store.quota_points_since(since):
        if r["kind"] not in ("session", "weekly_all"):
            continue
        h = r["observed_at"] // 3600 * 3600
        buckets.setdefault(h, {}).setdefault(r["kind"], {})[r["email"]] = r["percent"]
    series = []
    for h in sorted(buckets):
        row = {"t": h}
        for kind, label in (("session", "five_hour"), ("weekly_all", "weekly")):
            vals = list(buckets[h].get(kind, {}).values())
            row[label] = {"accounts": len(vals), "avg": round(sum(vals) / len(vals), 1) if vals else None,
                          "max": max(vals) if vals else None,
                          "over_80": sum(1 for v in vals if v >= 80), "over_90": sum(1 for v in vals if v >= 90)}
        series.append(row)
    return {"basis": "actual_subscription_quota", "hours": hours, "series": series,
            "note": "Per-account limits. Unused quota is not transferable between accounts."}


# ---------------------------------------------------------------- alerts
@router.get("/api/alerts")
async def list_alerts(_=viewer, hours: int = Query(168, ge=1, le=24 * 90)):
    return {"events": store.alert_events(int(time.time()) - hours * 3600)}


@router.get("/api/alerts/config")
async def get_alert_config(_=viewer):
    cfg = alerts.load_config(store)
    return {**cfg.model_dump(), "notify_token_configured": bool(settings.ntfy_token),
            "evaluator_enabled": settings.alerts_enabled}


@router.put("/api/alerts/config")
async def put_alert_config(body: AlertConfig, who=admin):
    _limit_admin(who)
    if body.channel.detail == "named" and not body.channel.private_channel_confirmed:
        raise HTTPException(status_code=400, detail="Named alerts need private_channel_confirmed=true: "
                                                    "employee names must only go to an access-controlled channel.")
    alerts.save_config(store, body)
    store.audit(who["actor"], "alerts.config", "", {"channel": body.channel.type, "detail": body.channel.detail})
    return body.model_dump()


@router.post("/api/alerts/test")
async def test_alert(who=admin):
    _limit_admin(who)
    cfg = alerts.load_config(store)
    status = await asyncio.to_thread(alerts.send, {"title": "Synergia: test", "severity": "info",
                                                   "message": "Test notification from Synergia. No employee data."},
                                     cfg)
    store.audit(who["actor"], "alerts.test", "", {"result": status})
    return {"result": status}


@router.get("/api/whoami")
async def whoami(who=viewer):
    """Role of the presented key, so the UI can hide admin-only actions."""
    return {"role": who["role"], "env": settings.env}
