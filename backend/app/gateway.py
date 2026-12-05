"""Synergia ingestion gateway: the only service meant for employee machines.

Routes (nothing else is served; no docs, no data reads):
  GET  /healthz                      liveness only
  POST /ingest/v1/preflight          installer check: network, TLS, invitation (does not consume it)
  POST /ingest/v1/enroll             single-use enrollment token -> reporter credential
  POST /ingest/v1/quota              actual quota observation      (Bearer reporter credential)
  POST /api/quota/observations       same, legacy path for older agents
  POST /ingest/v1/metrics            Claude Code OTLP/JSON metrics (Bearer reporter credential)
  POST /ingest/v1/rotate             rotate own reporter credential
  POST /ingest/v1/deactivate         revoke own credential (uninstall)
  GET  /ingest/v1/status             own enrollment status
  GET  /ingest/v1/agent.py|install.sh|install.ps1   public installer files (no secrets)

Metrics are checked against the enrolled identity and forwarded to the local
OpenTelemetry Collector; Prometheus, Grafana and the admin API stay private.

Run: python -m app.gateway

Listeners (one process):
  SYNERGIA_GATEWAY_HOST/_PORT          plain HTTP, loopback only (default 127.0.0.1:8787;
                                       local agents, SSH-tunnel pilot, API health checks)
  SYNERGIA_GATEWAY_TLS_HOST/_TLS_PORT  HTTPS for employee machines (e.g. 192.168.70.32:8443),
                                       with SYNERGIA_GATEWAY_TLS_CERT and _TLS_KEY
  SYNERGIA_GATEWAY_ALLOWED_CIDRS       source networks allowed to reach the gateway
                                       (comma separated; loopback is always allowed)
A non-loopback listener without TLS is refused.
"""
import ipaddress
import json
import logging
import os
import sys
import time
from contextlib import asynccontextmanager

import httpx
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, PlainTextResponse, Response

from . import __version__, onboarding
from .auth import client_ip, require_ingest
from .config import settings
from .ingest_common import OTEL_PER_MIN, accept_quota, verify_otlp
from .models import EnrollExchange, QuotaObservation
from .runtime import store
from .security import limiter

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
log = logging.getLogger("synergia.gateway")

MAX_METRICS_BYTES = 4 * 1024 * 1024
MAX_JSON_BYTES = 64 * 1024
NO_STORE = {"Cache-Control": "no-store"}


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.http = httpx.AsyncClient(timeout=10)
    log.info("Synergia ingestion gateway %s up. Collector=%s", __version__, settings.collector_otlp_url)
    yield
    await app.state.http.aclose()


app = FastAPI(title="Synergia ingestion gateway", version=__version__, lifespan=lifespan,
              docs_url=None, redoc_url=None, openapi_url=None)


def _parse_cidrs(raw: str) -> list:
    nets = []
    for part in (raw or "").split(","):
        part = part.strip()
        if part:
            nets.append(ipaddress.ip_network(part, strict=False))
    return nets


ALLOWED_NETS = _parse_cidrs(os.environ.get("SYNERGIA_GATEWAY_ALLOWED_CIDRS", ""))


def source_allowed(host: str | None, nets: list | None = None) -> bool:
    """Loopback is always allowed; other sources only from the approved networks."""
    nets = ALLOWED_NETS if nets is None else nets
    try:
        ip = ipaddress.ip_address(host or "")
    except ValueError:
        return False
    if ip.is_loopback:
        return True
    if getattr(ip, "ipv4_mapped", None):
        ip = ip.ipv4_mapped
    return any(ip in n for n in nets)


REFUSAL_LOG_S = 600       # audit a refused address at most once per 10 minutes
SEEN_UPDATE_S = 60        # record "reached from approved network" at most once a minute per network
RETRY_WINDOW_S = 900      # a just-used invitation may be re-sent from the same computer for 15 minutes
_refused_at: dict = {}
_seen_at: dict = {}


def _network_of(host: str):
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return None
    if getattr(ip, "ipv4_mapped", None):
        ip = ip.ipv4_mapped
    return next((n for n in ALLOWED_NETS if ip in n), None)


def _approved_text() -> str:
    return ", ".join(map(str, ALLOWED_NETS)) or "none configured"


@app.middleware("http")
async def _source_filter(request: Request, call_next):
    host = request.client.host if request.client else None
    now = time.time()
    if not source_allowed(host):
        log.warning("refused connection from non-approved network %s", host)
        key = host or "unknown"
        if now - _refused_at.get(key, 0) > REFUSAL_LOG_S:
            _refused_at[key] = now
            try:  # diagnostics for the admin dashboard; never block the response on it
                store.audit(f"ip:{key}", "gateway.network_refused", "", {"ip": key, "path": request.url.path}, key)
            except Exception:  # noqa: BLE001
                log.exception("could not record refused connection")
        return JSONResponse(status_code=403, content={
            "detail": f"Your computer ({key}) is not on an approved office network ({_approved_text()}). "
                      "Connect to the office network and run the setup again.",
            "code": "network_not_approved", "client_ip": key})
    server_host = (request.scope.get("server") or ("", 0))[0]
    # A request from the server's own address (health checks, provisioning) is not evidence
    # that an office computer can get through the firewall.
    net = _network_of(host) if host and host != server_host else None
    if net is not None and now - _seen_at.get(str(net), 0) > SEEN_UPDATE_S:
        _seen_at[str(net)] = now
        try:
            seen = store.kv_get("gateway_seen", {}) or {}
            seen[str(net)] = {"at": int(now), "ip": host}
            store.kv_set("gateway_seen", seen)
        except Exception:  # noqa: BLE001
            log.exception("could not record network activity")
    return await call_next(request)
ingest = Depends(require_ingest())


def _reporter_only(who: dict) -> dict:
    if who["role"] != "reporter" or not who.get("employee"):
        raise HTTPException(status_code=403, detail="An employee reporter credential is required.")
    return who


async def _body(request: Request, limit: int) -> bytes:
    length = request.headers.get("content-length")
    if length and length.isdigit() and int(length) > limit:
        raise HTTPException(status_code=413, detail="Request body too large.")
    data = b""
    async for chunk in request.stream():
        data += chunk
        if len(data) > limit:
            raise HTTPException(status_code=413, detail="Request body too large.")
    return data


@app.get("/healthz")
async def healthz():
    return {"status": "ok"}


# ---------------------------------------------------------------- enrollment
_INVITE_HELP = {
    "used": "This setup file was already used. If this computer is not connected, ask your administrator "
            "for a new setup file.",
    "expired": "This setup file has expired (setup files work for 24 hours). Ask your administrator for a new one.",
    "revoked": "This setup file was replaced or cancelled. Ask your administrator for the latest one.",
}


@app.post("/ingest/v1/preflight")
async def preflight(request: Request):
    """Installer connectivity check before the disclosure. Does not consume the invitation."""
    ip = client_ip(request)
    if not limiter.allow(f"preflight:{ip}", 30):
        raise HTTPException(status_code=429, detail="Too many attempts; wait a minute and run the setup again.")
    body = json.loads((await _body(request, MAX_JSON_BYTES)) or b"{}")
    token = str(body.get("token") or "")
    hostname = str((body.get("host") or {}).get("hostname") or "")[:63]
    net = _network_of(ip)
    out = {"gateway": "ok", "client_ip": ip, "network": str(net) if net else ("loopback" if ip.startswith("127.") else None),
           "server_time": int(time.time())}
    if not token:
        return out
    inv = store.find_invitation(token)
    if not inv:
        raise HTTPException(status_code=401, detail="This setup file's invitation is not valid. "
                                                    "Ask your administrator for a new setup file.")
    emp = store.get_employee(inv["employee_id"])
    if not emp or emp["status"] == "offboarded":
        raise HTTPException(status_code=410, detail="This enrollment is no longer active.")
    store.note_invitation(inv["id"], seen_ip=ip)
    now = int(time.time())
    if inv["revoked_at"]:
        state = "revoked"
    elif inv["used_at"]:
        retry_ok = (now - inv["used_at"] <= RETRY_WINDOW_S and hostname
                    and (inv.get("used_hostname") or "") == hostname)
        state = "retry" if retry_ok else "used"
    elif inv["expires_at"] < now:
        state = "expired"
    else:
        state = "valid"
    if state in _INVITE_HELP:
        raise HTTPException(status_code=410, detail=_INVITE_HELP[state])
    email = str(body.get("email") or "").strip().lower()
    if email and email != (emp["email"] or ""):
        store.note_invitation(inv["id"], error="email_mismatch")
        raise HTTPException(status_code=403, detail=f"Claude Code on this computer is signed in as {email}, but this "
                            "setup file is for a different account. In Claude Code run /logout, sign in with your "
                            "own work account, then run the same setup file again.")
    out.update({"invitation": state, "employee": emp["full_name"], "expires_at": inv["expires_at"]})
    return out


@app.post("/ingest/v1/enroll")
async def enroll(body: EnrollExchange, request: Request):
    ip = client_ip(request)
    if not limiter.allow(f"enroll:{ip}", 10):
        raise HTTPException(status_code=429, detail="Too many enrollment attempts; wait a minute.")
    inv, reason = store.redeem_invitation(body.token)
    if not inv and reason == "used":
        retry = await _retry_enrollment(body, ip)
        if retry is not None:
            return retry
    if not inv:
        store.audit(f"ip:{ip}", "enroll.rejected", "", {"reason": reason}, ip)
        code = 410 if reason in ("used", "expired", "revoked") else 401
        raise HTTPException(status_code=code, detail=f"Enrollment token not accepted ({reason}). "
                                                     "Ask your administrator for a new invitation.")
    emp = store.get_employee(inv["employee_id"])
    if not emp or emp["status"] == "offboarded":
        raise HTTPException(status_code=410, detail="This enrollment is no longer active.")

    store.note_invitation(inv["id"], seen_ip=ip)
    _check_identity(body, emp, ip, inv["id"])
    ident = body.identity
    try:
        token, cred = store.consume_invitation_and_issue(inv, settings.credential_ttl_days, {
            "disclosure_version": body.consent.disclosure_version,
            "org_id": ident.org_id, "subscription_type": ident.subscription_type,
            "os": body.host.os, "hostname": body.host.hostname,
        })
    except ValueError:
        raise HTTPException(status_code=410, detail="Enrollment token already used.")
    store.audit(f"enroll:{emp['id']}", "enroll.completed", emp["id"],
                {"credential": cred["id"], "os": body.host.os, "agent": body.agent_version}, ip)
    return _enroll_response(token, cred, emp)


def _check_identity(body: EnrollExchange, emp: dict, ip: str, inv_id: str) -> None:
    def deny(reason_code: str, msg: str, status: int = 403):
        store.audit(f"enroll:{emp['id']}", "enroll.identity_rejected", emp["id"], {"reason": reason_code}, ip)
        store.record_rejection(emp["id"], f"enroll:{reason_code}")
        store.note_invitation(inv_id, error=reason_code)
        raise HTTPException(status_code=status, detail=msg)

    ident = body.identity
    if not body.consent.granted:
        deny("no_consent", "Monitoring was not authorized; nothing was enrolled.", 400)
    if ident.email != (emp["email"] or ""):
        deny("email_mismatch", "The Claude account signed in on this machine does not match the account "
                               "this invitation was issued for. Sign in with your own work account.")
    domain = ident.email.rsplit("@", 1)[-1]
    if settings.allowed_email_domains and domain not in settings.allowed_email_domains:
        deny("domain", "This email domain is not allowed for enrollment.")
    if settings.org_id and ident.org_id != settings.org_id:
        deny("org_mismatch", "The signed-in Claude account is not a member of the configured organization.")


async def _retry_enrollment(body: EnrollExchange, ip: str):
    """Same computer re-sends a just-used token (lost response): issue a fresh credential."""
    inv = store.find_invitation(body.token)
    if not inv:
        return None
    emp = store.get_employee(inv["employee_id"])
    if not emp or emp["status"] != "active":
        return None
    _check_identity(body, emp, ip, inv["id"])
    issued = store.reissue_after_retry(inv, settings.credential_ttl_days, RETRY_WINDOW_S, body.host.hostname)
    if not issued:
        return None
    token, cred = issued
    store.note_invitation(inv["id"], seen_ip=ip)
    store.audit(f"enroll:{emp['id']}", "enroll.retry_reissued", emp["id"],
                {"credential": cred["id"], "os": body.host.os}, ip)
    return _enroll_response(token, cred, emp)


def _enroll_response(token: str, cred: dict, emp: dict) -> JSONResponse:
    return JSONResponse(headers=NO_STORE, content={
        "credential": token,
        "credential_id": cred["id"],
        "credential_expires_at": cred["expires_at"],
        "employee": {"id": emp["id"], "full_name": emp["full_name"], "email": emp["email"]},
        "paths": {"metrics": "/ingest/v1/metrics", "quota": "/ingest/v1/quota",
                  "status": "/ingest/v1/status", "rotate": "/ingest/v1/rotate"},
        "server_time": int(time.time()),
    })


# ---------------------------------------------------------------- reports
@app.post("/ingest/v1/quota", status_code=201)
@app.post("/api/quota/observations", status_code=201, include_in_schema=False)
async def quota(body: QuotaObservation, request: Request, who=ingest):
    if who["role"] != "reporter":
        # Admin keys are for the private API only, never the remote path.
        raise HTTPException(status_code=403, detail="A reporter credential is required here.")
    return accept_quota(body, who, client_ip(request))


@app.post("/ingest/v1/metrics")
async def metrics(request: Request, who=ingest):
    who = _reporter_only(who)
    emp = who["employee"]
    ip = client_ip(request)
    if not limiter.allow(f"otel:{who['actor']}", OTEL_PER_MIN):
        raise HTTPException(status_code=429, detail="Too many metric exports.")
    ctype = (request.headers.get("content-type") or "").split(";")[0].strip().lower()
    if ctype != "application/json":
        raise HTTPException(status_code=415, detail="Send OTLP as JSON: set "
                            "OTEL_EXPORTER_OTLP_METRICS_PROTOCOL=http/json (the Synergia installer does).")
    raw = await _body(request, MAX_METRICS_BYTES)
    try:
        payload = json.loads(raw or b"{}")
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid JSON.")
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="Invalid OTLP payload.")
    payload, uuid, err = verify_otlp(payload, emp)
    if err:
        store.audit(who["actor"], "otel.rejected", emp["id"], {"reason": err}, ip)
        store.record_rejection(emp["id"], f"otel:{err}")
        status = 400 if err in ("malformed", "account_uuid_missing") else 403
        raise HTTPException(status_code=status, detail=f"Telemetry rejected ({err}).")
    if uuid and not emp.get("account_uuid"):
        if not store.bind_account_uuid(emp["id"], uuid):
            store.audit(who["actor"], "otel.rejected", emp["id"], {"reason": "account_in_use"}, ip)
            store.record_rejection(emp["id"], "otel:account_in_use")
            raise HTTPException(status_code=403, detail="Telemetry rejected (account already enrolled to "
                                                        "another employee).")
    try:
        resp = await request.app.state.http.post(
            settings.collector_otlp_url + "/v1/metrics", content=json.dumps(payload),
            headers={"Content-Type": "application/json"})
    except httpx.HTTPError as exc:
        log.warning("Collector unreachable: %s", exc)
        raise HTTPException(status_code=503, detail="Telemetry backend unavailable; the client will retry.")
    if resp.status_code >= 300:
        raise HTTPException(status_code=502, detail=f"Collector returned HTTP {resp.status_code}.")
    now = int(time.time())
    if not emp.get("last_otel_at") or now - emp["last_otel_at"] > 30:
        store.touch_employee(emp["id"], "last_otel_at", now)
    return Response(content=resp.content or b"{}", media_type="application/json")


# ---------------------------------------------------------------- self-service
@app.get("/ingest/v1/status")
async def status(who=ingest):
    who = _reporter_only(who)
    emp = store.get_employee(who["employee"]["id"])
    return JSONResponse(headers=NO_STORE, content={
        "employee_id": emp["id"], "full_name": emp["full_name"], "status": emp["status"],
        "account_uuid_bound": bool(emp["account_uuid"]),
        "last_quota_at": emp["last_quota_at"], "last_otel_at": emp["last_otel_at"],
        "credential_expires_at": who["credential"]["expires_at"], "server_time": int(time.time()),
    })


@app.post("/ingest/v1/rotate")
async def rotate(request: Request, who=ingest):
    who = _reporter_only(who)
    if not limiter.allow(f"rotate:{who['credential']['id']}", 3, 3600):
        raise HTTPException(status_code=429, detail="Rotation rate limit reached.")
    token, cred = store.rotate_credential(who["credential"], settings.credential_ttl_days)
    return JSONResponse(headers=NO_STORE, content={
        "credential": token, "credential_id": cred["id"], "credential_expires_at": cred["expires_at"]})


@app.post("/ingest/v1/deactivate")
async def deactivate(request: Request, who=ingest):
    who = _reporter_only(who)
    store.revoke_credentials(who["employee"]["id"], who["actor"], "uninstalled by employee")
    store.audit(who["actor"], "employee.self_deactivate", who["employee"]["id"], {}, client_ip(request))
    return {"deactivated": True}


# ---------------------------------------------------------------- public files
@app.get("/ingest/v1/agent.py")
async def agent_file():
    return Response(content=onboarding.agent_bytes(), media_type="text/x-python",
                    headers={"X-Content-SHA256": onboarding.agent_sha256()})


@app.get("/ingest/v1/install.sh")
async def install_sh():
    return PlainTextResponse(onboarding.render_installer("linux"), media_type="text/x-shellscript")


@app.get("/ingest/v1/install.ps1")
async def install_ps1():
    return PlainTextResponse(onboarding.render_installer("windows"), media_type="text/plain")


# ---------------------------------------------------------------- entry point
def _is_loopback(host: str) -> bool:
    if host in ("localhost",):
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _listeners(env=os.environ) -> list[dict]:
    """Validated listener specs; raises ValueError on an unsafe configuration."""
    out = []
    host = env.get("SYNERGIA_GATEWAY_HOST", "127.0.0.1")
    port = int(env.get("SYNERGIA_GATEWAY_PORT", "8787"))
    cert = env.get("SYNERGIA_GATEWAY_TLS_CERT", "")
    key = env.get("SYNERGIA_GATEWAY_TLS_KEY", "")
    tls_host = env.get("SYNERGIA_GATEWAY_TLS_HOST", "")
    tls_port = int(env.get("SYNERGIA_GATEWAY_TLS_PORT", "8443"))
    if bool(cert) != bool(key):
        raise ValueError("Set both SYNERGIA_GATEWAY_TLS_CERT and SYNERGIA_GATEWAY_TLS_KEY.")
    if tls_host and not cert:
        raise ValueError("SYNERGIA_GATEWAY_TLS_HOST needs SYNERGIA_GATEWAY_TLS_CERT and _KEY.")
    if host:
        if tls_host or not cert:
            # plain listener: loopback only
            if not _is_loopback(host):
                raise ValueError("Refusing to bind the ingestion gateway to a non-loopback address without "
                                 "TLS. Provide approved certificates or use the SSH-tunnel pilot.")
            out.append({"host": host, "port": port})
        else:
            # legacy single-listener TLS mode (HOST/PORT with a certificate)
            out.append({"host": host, "port": port, "ssl_certfile": cert, "ssl_keyfile": key})
    if tls_host:
        for path in (cert, key):
            if not os.path.isfile(path):
                raise ValueError(f"TLS file not found: {path}")
        out.append({"host": tls_host, "port": tls_port, "ssl_certfile": cert, "ssl_keyfile": key})
    if not out:
        raise ValueError("No listener configured.")
    if any(not _is_loopback(l["host"]) for l in out) and not ALLOWED_NETS:
        raise ValueError("Set SYNERGIA_GATEWAY_ALLOWED_CIDRS (approved office networks) before exposing "
                         "the gateway beyond loopback.")
    return out


def main() -> int:
    import asyncio
    import uvicorn

    try:
        specs = _listeners()
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    # The app lifespan (shared HTTP client) runs once, on the first listener.
    servers = [uvicorn.Server(uvicorn.Config(app, proxy_headers=False, server_header=False,
                                             lifespan="on" if i == 0 else "off", **spec))
               for i, spec in enumerate(specs)]
    for spec in specs:
        log.info("listening on %s://%s:%s", "https" if spec.get("ssl_certfile") else "http",
                 spec["host"], spec["port"])
    if ALLOWED_NETS:
        log.info("approved source networks: %s", ", ".join(map(str, ALLOWED_NETS)))

    async def run():
        await asyncio.gather(*(s.serve() for s in servers))

    asyncio.run(run())
    return 0


if __name__ == "__main__":
    sys.exit(main())
