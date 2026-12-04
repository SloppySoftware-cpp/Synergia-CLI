"""Alert evaluation and delivery.

Rules (thresholds are administrator-configurable):
  * quota.five_hour / quota.weekly : actual usage crossed 80 / 90 / 100 %.
    Deduplicated per account, limit and reset window: each threshold fires
    once per window.
  * quota.stale       : an enrolled account's quota agent has not reported.
  * telemetry.missing : no OpenTelemetry received through the gateway since
    enrollment (or for longer than the grace period).
  * ingest.rejected   : a report was rejected (identity mismatch, revoked or
    expired credential).
Non-quota rules use a cooldown so a persistent condition is not repeated.

Privacy: every event is visible in the dashboard to authorized viewers.
External delivery (ntfy or webhook) sends only aggregate text unless the
administrator has set detail='named' AND confirmed the channel is private.
"""
import json
import logging
import time
import urllib.error
import urllib.request

from .config import settings
from .models import AlertConfig

log = logging.getLogger("synergia.alerts")

CONFIG_KEY = "alert_config"


def load_config(store) -> AlertConfig:
    raw = store.kv_get(CONFIG_KEY)
    try:
        return AlertConfig(**raw) if raw else AlertConfig()
    except Exception:
        log.warning("Stored alert config invalid; using defaults.")
        return AlertConfig()


def save_config(store, cfg: AlertConfig) -> None:
    store.kv_set(CONFIG_KEY, cfg.model_dump())


def _fmt_time(ts) -> str:
    return time.strftime("%d %b %H:%M %Z", time.localtime(ts)) if ts else "unknown"


def _who(emp: dict | None, email: str) -> str:
    if emp:
        return f"{emp['full_name']}" + (f" ({emp['team']})" if emp.get("team") else "")
    local, _, domain = email.partition("@")
    return f"{local[:2]}***@{domain}"


def evaluate(store, cfg: AlertConfig, now: int | None = None) -> list[dict]:
    """Return new alert events (already recorded and deduplicated)."""
    now = now or int(time.time())
    if not cfg.enabled:
        return []
    events: list[dict] = []
    employees = store.list_employees()
    by_email = {e["email"]: e for e in employees if e.get("email")}
    stale_after = settings.quota_stale_seconds

    def fire(key: str, rule: str, severity: str, message: str, emp=None, email=None,
             cooldown: int | None = None, group: str = ""):
        last = store.alert_fired(key)
        if last and (cooldown is None or now - last < cooldown):
            return
        store.mark_alert(key)
        aid = store.add_alert_event(rule, severity, message, emp["id"] if emp else None, email)
        events.append({"id": aid, "rule": rule, "severity": severity, "message": message,
                       "group": group or rule, "employee_id": emp["id"] if emp else None})

    # --- actual quota thresholds ---
    for email, entry in store.quota_entries().items():
        latest = entry.get("latest") or {}
        observed = latest.get("observed_at") or 0
        if now - observed > stale_after:
            continue  # stale values are not alerted on as if current
        emp = by_email.get(email)
        for lim in latest.get("limits") or []:
            kind, pct, reset = lim.get("kind", ""), lim.get("percent"), lim.get("resets_at")
            if pct is None or (reset and reset <= now):
                continue
            if kind == "session":
                thresholds, rule, label = cfg.five_hour_thresholds, "quota.five_hour", "five-hour"
            elif kind.startswith("weekly"):
                thresholds, rule, label = cfg.weekly_thresholds, "quota.weekly", "weekly"
            else:
                continue
            crossed = [t for t in thresholds if pct >= t]
            if not crossed:
                continue
            top = max(crossed)
            key = f"quota:{email}:{kind}:{reset}:{top:g}"
            for lower in crossed[:-1]:  # never fire a lower threshold after a higher one
                if not store.alert_fired(f"quota:{email}:{kind}:{reset}:{lower:g}"):
                    store.mark_alert(f"quota:{email}:{kind}:{reset}:{lower:g}")
            sev = "critical" if top >= 100 else ("high" if top >= 90 else "warning")
            what = "reached" if pct >= 100 else f"at {pct:.0f}%"
            fire(key, rule, sev,
                 f"{_who(emp, email)}: {label} limit {what} (threshold {top:g}%), resets {_fmt_time(reset)}.",
                 emp, email, group=f"{rule}:{top:g}")

    # --- connectivity of enrolled, consenting employees ---
    cooldown = cfg.cooldown_minutes * 60
    for emp in employees:
        if emp["status"] != "active":
            continue
        enrolled_at = emp.get("consent_at") or emp["created_at"]
        last_q = emp.get("last_quota_at")
        stale_s = cfg.stale_minutes * 60
        if (last_q is None and now - enrolled_at > stale_s) or (last_q and now - last_q > stale_s):
            age = "never" if last_q is None else f"{(now - last_q) // 60} min ago"
            fire(f"stale:{emp['id']}", "quota.stale", "warning",
                 f"{_who(emp, emp['email'] or '')}: no quota report (last {age}). Check the agent and network path.",
                 emp, emp["email"], cooldown=cooldown)
        elif last_q:
            store.db.execute("DELETE FROM alert_state WHERE key = ?", (f"stale:{emp['id']}",))
        grace = cfg.telemetry_grace_hours * 3600
        last_o = emp.get("last_otel_at")
        if (last_o is None and now - enrolled_at > grace) or (last_o and now - last_o > grace):
            fire(f"otel:{emp['id']}", "telemetry.missing", "info",
                 f"{_who(emp, emp['email'] or '')}: no OpenTelemetry received for over "
                 f"{cfg.telemetry_grace_hours} h (normal if Claude Code was not used).",
                 emp, emp["email"], cooldown=cooldown)
        rej_at = emp.get("last_rejection_at")
        if rej_at and now - rej_at < 3600:
            fire(f"rej:{emp['id']}:{rej_at}", "ingest.rejected", "high",
                 f"{_who(emp, emp['email'] or '')}: a report was rejected ({emp.get('last_rejection')}).",
                 emp, emp["email"], cooldown=None)
    return events


# ---------------------------------------------------------------- delivery
_RULE_TEXT = {
    "quota.five_hour": "five-hour limit",
    "quota.weekly": "weekly limit",
    "quota.stale": "stale quota reports",
    "telemetry.missing": "missing telemetry",
    "ingest.rejected": "rejected reports",
}
_PRIORITY = {"critical": "urgent", "high": "high", "warning": "default", "info": "low"}
_RANK = {"info": 0, "warning": 1, "high": 2, "critical": 3}


def compose(events: list[dict], cfg: AlertConfig) -> list[dict]:
    """Turn events into outbound messages, honouring the privacy setting."""
    named = cfg.channel.detail == "named" and cfg.channel.private_channel_confirmed
    if named:
        return [{"title": f"Synergia: {_RULE_TEXT.get(e['rule'], e['rule'])}", "message": e["message"],
                 "severity": e["severity"], "ids": [e["id"]]} for e in events]
    groups: dict[str, list[dict]] = {}
    for e in events:
        groups.setdefault(e["group"], []).append(e)
    out = []
    for group, evs in groups.items():
        rule, _, thr = group.partition(":")
        what = _RULE_TEXT.get(rule, rule)
        thr_text = f" crossed {thr}% of the" if thr else " with"
        n = len(evs)
        out.append({
            "title": f"Synergia: {what}",
            "message": f"{n} account{'s' if n != 1 else ''}{thr_text} {what}. Details in the Synergia dashboard.",
            "severity": max((e["severity"] for e in evs), key=lambda s: _RANK.get(s, 0)),
            "ids": [e["id"] for e in evs],
        })
    return out


def send(msg: dict, cfg: AlertConfig, timeout: int = 6) -> str:
    ch = cfg.channel
    if ch.type == "none" or not ch.url:
        return "dashboard"
    headers = {"User-Agent": "synergia-alerts/1"}
    if settings.ntfy_token:
        headers["Authorization"] = f"Bearer {settings.ntfy_token}"
    if ch.type == "ntfy":
        headers.update({"Title": msg["title"], "Priority": _PRIORITY.get(msg["severity"], "default"),
                        "Tags": "warning"})
        data = msg["message"].encode()
    else:
        headers["Content-Type"] = "application/json"
        data = json.dumps({"title": msg["title"], "message": msg["message"],
                           "severity": msg["severity"], "at": int(time.time())}).encode()
    req = urllib.request.Request(ch.url, data=data, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return f"{ch.type}:ok" if resp.status < 300 else f"{ch.type}:http{resp.status}"
    except urllib.error.HTTPError as exc:
        return f"{ch.type}:http{exc.code}"
    except (urllib.error.URLError, OSError) as exc:
        log.warning("Alert delivery failed: %s", exc)
        return f"{ch.type}:failed"


def run_once(store, now: int | None = None) -> dict:
    cfg = load_config(store)
    events = evaluate(store, cfg, now)
    delivered = 0
    for msg in compose(events, cfg) if events else []:
        status = send(msg, cfg)
        delivered += status.endswith(":ok")
        for aid in msg["ids"]:
            store.set_alert_delivery(aid, status)
    return {"events": len(events), "delivered": delivered}
