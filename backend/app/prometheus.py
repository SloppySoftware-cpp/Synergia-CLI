"""Thin async Prometheus HTTP API client with PromQL-safe label filtering."""
import logging
import re

import httpx

from .config import settings

log = logging.getLogger("synergia.prometheus")

# Label values we accept in filters. Rejecting everything else prevents PromQL
# injection via the query string (we only ever build exact `label="value"` matchers).
_SAFE_VALUE = re.compile(r"^[A-Za-z0-9._:@/-]+$")

# Map public filter names -> Prometheus label names (dots become underscores).
FILTER_LABELS = {
    "user": "user_account_uuid",
    "model": "model",
    "team": "team_name",
}


class PrometheusError(RuntimeError):
    pass


def validate_filter_value(name: str, value: str) -> str:
    if not _SAFE_VALUE.match(value) or len(value) > 200:
        raise ValueError(f"Invalid value for filter '{name}'.")
    return value


def build_selector(filters: dict[str, str | None], extra: str = "") -> str:
    """Build a `{label="v",...}` selector from validated public filters."""
    parts = []
    for name, label in FILTER_LABELS.items():
        value = filters.get(name)
        if value is None or value == "":
            continue
        validate_filter_value(name, value)
        parts.append(f'{label}="{value}"')
    if extra:
        parts.append(extra)
    return "{" + ",".join(parts) + "}" if parts else ""


class PrometheusClient:
    def __init__(self, base_url: str | None = None) -> None:
        self.base_url = (base_url or settings.prometheus_url).rstrip("/")
        self._client = httpx.AsyncClient(timeout=15.0)

    async def aclose(self) -> None:
        await self._client.aclose()

    async def _get(self, path: str, params: dict) -> dict:
        try:
            resp = await self._client.get(self.base_url + path, params=params)
        except httpx.HTTPError as exc:
            log.warning("Prometheus unreachable: %s", exc)
            raise PrometheusError("Prometheus is unreachable.") from exc
        if resp.status_code != 200:
            raise PrometheusError(f"Prometheus returned HTTP {resp.status_code}.")
        payload = resp.json()
        if payload.get("status") != "success":
            raise PrometheusError(payload.get("error", "Prometheus query failed."))
        return payload["data"]

    async def query(self, expr: str, time: int | None = None) -> list[dict]:
        """Instant query. Returns the raw result vector (possibly empty)."""
        params = {"query": expr}
        if time is not None:
            params["time"] = str(time)
        data = await self._get("/api/v1/query", params)
        return data.get("result", [])

    async def query_range(
        self, expr: str, start: int, end: int, step: int
    ) -> list[dict]:
        data = await self._get(
            "/api/v1/query_range",
            {"query": expr, "start": str(start), "end": str(end), "step": str(step)},
        )
        return data.get("result", [])

    async def healthy(self) -> bool:
        try:
            await self._get("/api/v1/query", {"query": "vector(1)"})
            return True
        except PrometheusError:
            return False


def scalar(result: list[dict]) -> float | None:
    """Collapse an instant result to one number, or None when there is no data.

    None means *unknown* (no telemetry), which callers must not render as zero.
    """
    if not result:
        return None
    try:
        return float(result[0]["value"][1])
    except (KeyError, IndexError, ValueError, TypeError):
        return None
