"""Credential generation and verification, and a small in-process rate limiter.

Secrets are 256-bit random values. Only an HMAC-SHA256 of each secret (keyed
with the server pepper) is stored, so a database copy alone cannot be used to
authenticate. Tokens carry a public id so lookup needs no secret comparison:

  enrollment invitation:  syn_enr_<id>.<secret>   single use, short-lived
  reporter credential:    syn_rep_<id>.<secret>   bound to one employee
"""
import hashlib
import hmac
import re
import secrets
import threading
import time
from collections import deque

from .config import settings

_TOKEN = re.compile(r"^syn_(enr|rep)_([A-Za-z0-9]{12,40})\.([A-Za-z0-9_-]{32,128})$")


def new_id(n: int = 16) -> str:
    alphabet = "abcdefghijklmnopqrstuvwxyz0123456789"
    return "".join(secrets.choice(alphabet) for _ in range(n))


def hash_secret(secret: str) -> str:
    return hmac.new(settings.secret_pepper.encode(), secret.encode(), hashlib.sha256).hexdigest()


def make_token(kind: str) -> tuple[str, str, str]:
    """Return (token, id, secret_hash) for kind 'enr' or 'rep'."""
    tid = new_id(20)
    secret = secrets.token_urlsafe(32)
    return f"syn_{kind}_{tid}.{secret}", tid, hash_secret(secret)


def parse_token(token: str | None, kind: str) -> tuple[str, str] | None:
    """Split a presented token into (id, secret) if well-formed and of `kind`."""
    if not token:
        return None
    m = _TOKEN.match(token.strip())
    if not m or m.group(1) != kind:
        return None
    return m.group(2), m.group(3)


def secret_matches(secret: str, stored_hash: str) -> bool:
    return hmac.compare_digest(hash_secret(secret), stored_hash)


def bearer(authorization: str | None) -> str | None:
    if not authorization:
        return None
    scheme, _, value = authorization.partition(" ")
    return value.strip() if scheme.lower() == "bearer" and value.strip() else None


class RateLimiter:
    """Sliding-window limiter keyed by an arbitrary string. Per process."""

    def __init__(self) -> None:
        self._hits: dict[str, deque] = {}
        self._lock = threading.Lock()

    def allow(self, key: str, limit: int, window_s: int = 60) -> bool:
        now = time.monotonic()
        with self._lock:
            q = self._hits.setdefault(key, deque())
            while q and now - q[0] > window_s:
                q.popleft()
            if len(q) >= limit:
                return False
            q.append(now)
            if len(self._hits) > 50000:  # bound memory under abuse
                for k in list(self._hits)[:10000]:
                    if not self._hits[k]:
                        del self._hits[k]
            return True


limiter = RateLimiter()
