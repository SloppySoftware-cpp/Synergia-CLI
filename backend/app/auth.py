"""API-key authentication and role-based access control."""
import hashlib
import hmac
import logging

from fastapi import Header, HTTPException, Request, status

from .config import settings
from .security import bearer

log = logging.getLogger("synergia.auth")

_ROLE_RANK = {"viewer": 1, "admin": 2}


def _match_key(presented: str) -> str | None:
    """Return the role for a presented key, using constant-time comparison."""
    role_found = None
    # Compare against every configured key so timing does not reveal which matched.
    for key, role in settings.api_keys.items():
        if hmac.compare_digest(presented, key):
            role_found = role
    return role_found


def require_role(minimum: str):
    """Dependency factory. Returns a dependency that enforces >= `minimum` role."""
    needed = _ROLE_RANK[minimum]

    async def dependency(x_api_key: str | None = Header(default=None)) -> dict:
        if not settings.api_keys:
            # Fail closed: no keys configured means the API is not usable.
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="API authentication is not configured.",
            )
        if not x_api_key:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Missing X-API-Key header.",
                headers={"WWW-Authenticate": "ApiKey"},
            )
        role = _match_key(x_api_key)
        if role is None:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid API key."
            )
        if _ROLE_RANK[role] < needed:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Requires {minimum} role.",
            )
        return {"role": role, "actor": f"{role}:{_fingerprint(x_api_key)}"}

    return dependency


def _fingerprint(key: str) -> str:
    """Short, non-reversible key fingerprint for audit records."""
    return hashlib.sha256(key.encode()).hexdigest()[:10]


def client_ip(request: Request) -> str:
    if settings.trust_proxy:
        fwd = request.headers.get("x-forwarded-for", "")
        if fwd:
            return fwd.split(",")[0].strip()[:64]
    return (request.client.host if request.client else "")[:64]


def require_ingest():
    """Dependency for quota ingestion.

    Accepts, in order:
      * an employee reporter credential (Authorization: Bearer syn_rep_...),
        bound to exactly one enrolled employee and account email;
      * a legacy reporter key from SYNERGIA_REPORTER_KEYS (X-API-Key). Keys
        not bound to an email are refused when SYNERGIA_ENV=production;
      * an admin key (X-API-Key), for manual/backfill use.
    Reporter credentials can only write; require_role never accepts them.
    Returns {"role", "bound_email", "employee", "credential", "actor"}.
    """

    async def dependency(
        request: Request,
        x_api_key: str | None = Header(default=None),
        authorization: str | None = Header(default=None),
    ) -> dict:
        from .runtime import store  # late import: avoids a cycle at module load

        token = bearer(authorization)
        if token:
            cred, emp, reason = store.authenticate_reporter(token)
            if emp is None:
                if cred is not None:
                    store.audit("gateway", "auth.reporter_rejected", cred["employee_id"],
                                {"reason": reason}, client_ip(request))
                raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED,
                                    detail=f"Reporter credential not accepted ({reason}).",
                                    headers={"WWW-Authenticate": "Bearer"})
            return {"role": "reporter", "bound_email": emp["email"], "employee": emp,
                    "credential": cred, "actor": f"reporter:{emp['id']}"}

        if not (settings.api_keys or settings.reporter_keys):
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="API authentication is not configured.",
            )
        if not x_api_key:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Missing credential.",
                headers={"WWW-Authenticate": "Bearer"},
            )
        bound = None
        matched_reporter = False
        for key, email in settings.reporter_keys.items():
            if hmac.compare_digest(x_api_key, key):
                matched_reporter, bound = True, email or None
        if matched_reporter:
            if bound is None and settings.production:
                raise HTTPException(status_code=status.HTTP_403_FORBIDDEN,
                                    detail="Unbound reporter keys are disabled in production.")
            return {"role": "reporter", "bound_email": bound, "employee": None, "credential": None,
                    "actor": f"legacy-reporter:{_fingerprint(x_api_key)}"}
        role = _match_key(x_api_key)
        if role == "admin":
            return {"role": "admin", "bound_email": None, "employee": None, "credential": None,
                    "actor": f"admin:{_fingerprint(x_api_key)}"}
        if role is not None:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN,
                                detail="Requires reporter or admin role.")
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid API key.")

    return dependency
