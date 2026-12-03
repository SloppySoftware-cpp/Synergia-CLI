"""Synergia CLI usage-monitoring API.

Reads Claude Code OpenTelemetry metrics from Prometheus and the enrollment /
resource store. Distinguishes observed consumption, estimated cost, and quota.
Missing telemetry is reported as null (Unknown), never as zero.
"""
import datetime as dt
import json
import logging
import math
import time
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from . import __version__
from .auth import require_role
from .config import settings
from .models import AddResource, EnrollUser
from .prometheus import PrometheusClient, PrometheusError, build_selector, scalar
from .store import Store

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
log = logging.getLogger("synergia.api")

TOKEN_TYPES = ("input", "output", "cacheRead", "cacheCreation")
MAX_RANGE_DAYS = 400
# Cumulative totals look back over the retention window so a series that the
# collector has expired (idle user) still contributes its last known value.
LOOKBACK = "90d"


def lot(metric: str, selector: str) -> str:
    """Last cumulative value of each series within the lookback window."""
    return f"last_over_time({metric}{selector}[{LOOKBACK}])"

store = Store(settings.data_dir)


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.prom = PrometheusClient()
    log.info("Synergia API %s up. Prometheus=%s", __version__, settings.prometheus_url)
    yield
    await app.state.prom.aclose()


app = FastAPI(title="Synergia CLI Usage API", version=__version__, lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_methods=["GET", "POST", "DELETE"],
    allow_headers=["X-API-Key", "Content-Type"],
)

viewer = Depends(require_role("viewer"))
admin = Depends(require_role("admin"))


@app.exception_handler(ValueError)
async def _value_error(request: Request, exc: ValueError):
    # Invalid filter values (e.g. injection attempts) are client errors.
    return JSONResponse(status_code=400, content={"detail": str(exc)})


# ---------- helpers ----------
def _parse_dt(value: str, end: bool) -> int:
    try:
        if len(value) == 10:  # YYYY-MM-DD
            d = dt.date.fromisoformat(value)
            base = dt.datetime(d.year, d.month, d.day, tzinfo=dt.timezone.utc)
            if end:
                base += dt.timedelta(days=1)
            return int(base.timestamp())
        parsed = dt.datetime.fromisoformat(value)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=dt.timezone.utc)
        return int(parsed.timestamp())
    except ValueError:
        raise HTTPException(status_code=400, detail=f"Invalid date: {value!r}")


def resolve_window(start: str | None, end: str | None) -> tuple[int, int]:
    now = int(time.time())
    end_ts = _parse_dt(end, end=True) if end else now
    start_ts = _parse_dt(start, end=False) if start else end_ts - settings.default_window_days * 86400
    if start_ts >= end_ts:
        raise HTTPException(status_code=400, detail="start must be before end.")
    if end_ts - start_ts > MAX_RANGE_DAYS * 86400:
        raise HTTPException(status_code=400, detail=f"Range exceeds {MAX_RANGE_DAYS} days.")
    return start_ts, end_ts


def filters_from(user, model, team) -> dict:
    return {"user": user, "model": model, "team": team}


async def q(prom, expr, time_ts=None):
    try:
        return await prom.query(expr, time=time_ts)
    except PrometheusError as exc:
        raise HTTPException(status_code=503, detail=str(exc))


def _num(v):
    return v if (v is not None and math.isfinite(v)) else None


# ---------- endpoints ----------
@app.get("/api/health")
async def health():
    prom = app.state.prom
    ok = await prom.healthy()
    return {
        "status": "ok",
        "service": "synergia-usage-api",
        "version": __version__,
        "prometheus_reachable": ok,
        "time": int(time.time()),
    }


@app.get("/api/usage/summary")
async def usage_summary(
    _=viewer,
    user: str | None = Query(None),
    model: str | None = Query(None),
    team: str | None = Query(None),
):
    """Observed consumption to date (cumulative). Filters narrow by user/model/team.

    Totals are cumulative counters, so they capture each series' full value
    (OTel cumulative + Prometheus `increase()` would drop a series' birth value).
    Use /api/usage/history for the date-ranged trend.
    """
    prom = app.state.prom
    sel = build_selector(filters_from(user, model, team))

    tokens = {}
    for t in TOKEN_TYPES:
        sub = build_selector(filters_from(user, model, team), extra=f'type="{t}"')
        tokens[t] = _num(scalar(await q(prom, f"sum({lot('claude_code_token_usage', sub)})")))
    present = [v for v in tokens.values() if v is not None]
    total_tokens = sum(present) if present else None

    cost = _num(scalar(await q(prom, f"sum({lot('claude_code_cost_usage', sel)})")))
    sessions = _num(scalar(await q(prom, f"sum({lot('claude_code_session_count', sel)})")))
    active = _num(scalar(await q(prom, f"sum({lot('claude_code_active_time_total', sel)})")))
    active_users = _num(scalar(await q(
        prom, f"count(count by (user_account_uuid)({lot('claude_code_session_count', sel)}))"
    )))

    last_activity = await _last_activity(prom, sel)
    return {
        "basis": "cumulative_observed_to_date",
        "tokens": tokens,
        "total_tokens": total_tokens,
        "estimated_cost_usd": cost,
        "cost_note": "Client-side estimate at list price, excl. tax. Not a bill.",
        "sessions": None if sessions is None else int(sessions),
        "active_time_seconds": active,
        "active_users": None if active_users is None else int(active_users),
        "last_activity": last_activity,
    }


async def _last_activity(prom, sel):
    """Most recent timestamp (to the hour) where token usage increased, or None."""
    step = 3600
    end_ts = int(time.time())
    try:
        res = await prom.query_range(
            f"sum(increase(claude_code_token_usage{sel}[{step}s]))",
            end_ts - 30 * 86400, end_ts, step,
        )
    except PrometheusError:
        return None
    last = None
    for series in res:
        for ts, val in series.get("values", []):
            try:
                if float(val) > 0:
                    last = max(last or 0, int(float(ts)))
            except (ValueError, TypeError):
                continue
    return last


@app.get("/api/usage/users")
async def usage_users(
    _=viewer,
    user: str | None = Query(None),
    model: str | None = Query(None),
    team: str | None = Query(None),
):
    """Per-user observed consumption to date (cumulative)."""
    prom = app.state.prom
    fil = filters_from(user, model, team)
    umap = store.user_map()

    by_uuid: dict[str, dict] = {}

    def row(uuid):
        if uuid not in by_uuid:
            meta = umap.get(uuid, {})
            by_uuid[uuid] = {
                "account_uuid": uuid,
                "label": meta.get("label") or "",
                "team": meta.get("team") or "",
                "enrolled": uuid in umap,
                "tokens": {t: None for t in TOKEN_TYPES},
                "total_tokens": None,
                "estimated_cost_usd": None,
                "sessions": None,
            }
        return by_uuid[uuid]

    for t in TOKEN_TYPES:
        sub = build_selector(fil, extra=f'type="{t}"')
        for s in await q(prom, f"sum by (user_account_uuid)({lot('claude_code_token_usage', sub)})"):
            uuid = s["metric"].get("user_account_uuid")
            if uuid:
                row(uuid)["tokens"][t] = _num(float(s["value"][1]))

    sel = build_selector(fil)
    for s in await q(prom, f"sum by (user_account_uuid)({lot('claude_code_cost_usage', sel)})"):
        uuid = s["metric"].get("user_account_uuid")
        if uuid:
            row(uuid)["estimated_cost_usd"] = _num(float(s["value"][1]))
    for s in await q(prom, f"sum by (user_account_uuid)({lot('claude_code_session_count', sel)})"):
        uuid = s["metric"].get("user_account_uuid")
        if uuid:
            row(uuid)["sessions"] = int(float(s["value"][1]))

    for r in by_uuid.values():
        vals = [v for v in r["tokens"].values() if v is not None]
        r["total_tokens"] = sum(vals) if vals else None

    rows = sorted(by_uuid.values(), key=lambda r: (r["total_tokens"] or 0), reverse=True)
    return {"basis": "cumulative_observed_to_date", "users": rows, "count": len(rows)}


@app.get("/api/usage/models")
async def usage_models(
    _=viewer,
    user: str | None = Query(None),
    team: str | None = Query(None),
):
    """Per-model observed consumption to date (cumulative)."""
    prom = app.state.prom
    fil = filters_from(user, None, team)
    sel = build_selector(fil)
    models: dict[str, dict] = {}

    def row(m):
        return models.setdefault(m, {"model": m, "total_tokens": None, "estimated_cost_usd": None})

    for s in await q(prom, f"sum by (model)({lot('claude_code_token_usage', sel)})"):
        m = s["metric"].get("model", "unknown")
        row(m)["total_tokens"] = _num(float(s["value"][1]))
    for s in await q(prom, f"sum by (model)({lot('claude_code_cost_usage', sel)})"):
        m = s["metric"].get("model", "unknown")
        row(m)["estimated_cost_usd"] = _num(float(s["value"][1]))

    rows = sorted(models.values(), key=lambda r: (r["total_tokens"] or 0), reverse=True)
    return {"basis": "cumulative_observed_to_date", "models": rows}


@app.get("/api/usage/history")
async def usage_history(
    _=viewer,
    user: str | None = Query(None),
    model: str | None = Query(None),
    team: str | None = Query(None),
    start: str | None = Query(None),
    end: str | None = Query(None),
    interval: str = Query("day", pattern="^(day|week)$"),
):
    prom = app.state.prom
    start_ts, end_ts = resolve_window(start, end)
    step = 86400 if interval == "day" else 7 * 86400
    sel = build_selector(filters_from(user, model, team))

    async def series(expr):
        try:
            res = await prom.query_range(expr, start_ts, end_ts, step)
        except PrometheusError as exc:
            raise HTTPException(status_code=503, detail=str(exc))
        if not res:
            return []
        return [{"t": int(float(ts)), "v": _num(float(v))} for ts, v in res[0].get("values", [])]

    return {
        "window": {"start": start_ts, "end": end_ts, "interval": interval, "step_seconds": step},
        "tokens": await series(f"sum(increase(claude_code_token_usage{sel}[{step}s]))"),
        "estimated_cost_usd": await series(f"sum(increase(claude_code_cost_usage{sel}[{step}s]))"),
        "sessions": await series(f"sum(increase(claude_code_session_count{sel}[{step}s]))"),
    }


@app.get("/api/usage/quota")
async def usage_quota(_=viewer):
    """Actual subscription quota, kept strictly separate from consumption.

    Sourced only from the koinos status-line collector snapshot. On the Team
    plan Claude Code exposes no rate-limit windows, so this is Unknown.
    """
    base = {
        "source": "claude_code_statusline",
        "note": "Subscription quota, not consumption. Claude Code reports rate_limits only for Pro/Max/Ultra; Team/Enterprise seats are Unknown.",
        "observed_at": None,
        "windows": {"five_hour": None, "seven_day": None},
    }
    path = settings.quota_snapshot
    if not path or not path.exists():
        base["available"] = False
        return base
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        windows = raw.get("windows") if isinstance(raw, dict) else None
        out = {"five_hour": None, "seven_day": None}
        if isinstance(windows, dict):
            for k in out:
                w = windows.get(k)
                if isinstance(w, dict) and isinstance(w.get("used_percentage"), (int, float)):
                    out[k] = {"used_percentage": w["used_percentage"], "resets_at": w.get("resets_at")}
        base.update({"available": True, "observed_at": raw.get("observed_at"), "windows": out})
    except (OSError, ValueError):
        base["available"] = False
    return base


@app.get("/api/users")
async def list_users(_=viewer):
    """Enrolled users, plus account UUIDs seen in telemetry but not yet enrolled."""
    prom = app.state.prom
    enrolled = store.user_map()
    seen = set()
    try:
        for s in await prom.query(f"count by (user_account_uuid)({lot('claude_code_session_count', '')})"):
            uuid = s["metric"].get("user_account_uuid")
            if uuid:
                seen.add(uuid)
    except PrometheusError:
        pass
    users = []
    for uuid in sorted(set(enrolled) | seen):
        meta = enrolled.get(uuid, {})
        users.append({
            "account_uuid": uuid,
            "label": meta.get("label") or "",
            "team": meta.get("team") or "",
            "enrolled": uuid in enrolled,
            "has_telemetry": uuid in seen,
        })
    return {"users": users, "count": len(users)}


@app.post("/api/users", status_code=201)
async def enroll_user(body: EnrollUser, _=admin):
    return store.add_user(body.model_dump())


@app.delete("/api/users/{account_uuid}")
async def unenroll_user(account_uuid: str, _=admin):
    if not store.remove_user(account_uuid):
        raise HTTPException(status_code=404, detail="Not enrolled.")
    return {"removed": account_uuid}


@app.get("/api/resources")
async def list_resources(_=viewer):
    return {"resources": store.list_resources()}


@app.post("/api/resources", status_code=201)
async def add_resource(body: AddResource, _=admin):
    return store.add_resource(body.model_dump())
