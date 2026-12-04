"""Ingestion logic shared by the API (loopback) and the ingestion gateway.

Identity rule: the server decides who a report belongs to from the credential,
never from client-supplied labels. Client-supplied identity fields (email,
organization, account UUID) are only compared against the enrolled identity
and rejected on mismatch.
"""
import logging
import time

from fastapi import HTTPException

from .config import settings
from .models import QuotaObservation
from .runtime import store
from .security import limiter

log = logging.getLogger("synergia.ingest")

QUOTA_PER_MIN = 30
OTEL_PER_MIN = 240


def reject(who: dict, status: int, reason: str, detail: str, ip: str = ""):
    emp = who.get("employee")
    target = emp["id"] if emp else ""
    store.audit(who.get("actor", "unknown"), "ingest.rejected", target, {"reason": reason}, ip)
    if emp:
        store.record_rejection(emp["id"], reason)
    raise HTTPException(status_code=status, detail=detail)


def accept_quota(body: QuotaObservation, who: dict, ip: str = "") -> dict:
    if not limiter.allow(f"quota:{who['actor']}", QUOTA_PER_MIN):
        raise HTTPException(status_code=429, detail="Too many quota reports; slow down.")
    now = int(time.time())
    if body.observed_at > now + 300 or body.observed_at < now - 86400:
        raise HTTPException(status_code=400, detail="observed_at must be within the last 24 hours.")
    email = body.subject.email
    if who.get("bound_email") and who["bound_email"] != email:
        reject(who, 403, "email_mismatch", "This credential is bound to a different account.", ip)
    emp = who.get("employee")
    if emp is not None:
        if settings.org_id and body.subject.org_id != settings.org_id:
            reject(who, 403, "org_mismatch", "The signed-in Claude account is not in the configured organization.", ip)
    else:
        emp = store.employee_by_email(email)
    stored = store.add_quota_observation(body.model_dump(by_alias=True), who["role"],
                                         emp["id"] if emp else None)
    if emp:
        store.touch_employee(emp["id"], "last_quota_at", now)
    log.info("Quota observation accepted (%s limits, via %s).", len(body.limits), who["role"])
    return {"accepted": True, "observed_at": stored["observed_at"],
            "duplicate": bool(stored.get("duplicate"))}


# ---------------------------------------------------------------- OTLP/JSON checks
_DP_KINDS = ("sum", "gauge", "histogram", "exponentialHistogram", "summary")


def _attr_value(attr: dict):
    v = attr.get("value") or {}
    for k in ("stringValue", "intValue", "doubleValue", "boolValue"):
        if k in v:
            return v[k]
    return None


def verify_otlp(payload: dict, emp: dict) -> tuple[dict, str | None, str | None]:
    """Check every data point's identity against the enrolled employee.

    Returns (sanitized_payload, account_uuid_seen, error_reason). The payload is
    modified in place: user.email is removed everywhere, and a missing
    user.account_uuid is filled from the bound account.
    """
    rms = payload.get("resourceMetrics")
    if not isinstance(rms, list):
        return payload, None, "malformed"
    want_email = (emp.get("email") or "").lower()
    bound = emp.get("account_uuid")
    seen: set[str] = set()
    datapoints = []
    for rm in rms:
        if not isinstance(rm, dict):
            return payload, None, "malformed"
        res = rm.get("resource") or {}
        res_attrs = res.get("attributes") or []
        for a in res_attrs:
            if a.get("key") == "user.account_uuid":
                seen.add(str(_attr_value(a)))
            if a.get("key") == "user.email" and want_email and str(_attr_value(a)).lower() != want_email:
                return payload, None, "email_mismatch"
        res["attributes"] = [a for a in res_attrs if a.get("key") != "user.email"]
        for sm in rm.get("scopeMetrics") or []:
            for m in sm.get("metrics") or []:
                for kind in _DP_KINDS:
                    for dp in (m.get(kind) or {}).get("dataPoints") or []:
                        attrs = dp.get("attributes") or []
                        for a in attrs:
                            key = a.get("key")
                            if key == "user.account_uuid":
                                seen.add(str(_attr_value(a)))
                            elif key == "user.email" and want_email and str(_attr_value(a)).lower() != want_email:
                                return payload, None, "email_mismatch"
                            elif key == "organization.id" and settings.org_id and str(_attr_value(a)) != settings.org_id:
                                return payload, None, "org_mismatch"
                        dp["attributes"] = [a for a in attrs if a.get("key") != "user.email"]
                        datapoints.append(dp)
    seen.discard("None")
    if len(seen) > 1:
        return payload, None, "multiple_accounts"
    uuid = next(iter(seen), None)
    if bound and uuid and uuid != bound:
        return payload, None, "account_mismatch"
    if not uuid and not bound:
        return payload, None, "account_uuid_missing"
    fill = bound or uuid
    for dp in datapoints:
        if not any(a.get("key") == "user.account_uuid" for a in dp["attributes"]):
            dp["attributes"].append({"key": "user.account_uuid", "value": {"stringValue": fill}})
    return payload, uuid, None
