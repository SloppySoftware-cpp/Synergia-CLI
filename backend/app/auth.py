"""API-key authentication and role-based access control."""
import hmac
import logging

from fastapi import Header, HTTPException, status

from .config import settings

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
        return {"role": role}

    return dependency
