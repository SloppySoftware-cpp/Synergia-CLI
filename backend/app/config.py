"""Runtime configuration, read from the environment (see .env.example)."""
import os
from pathlib import Path


def _split(value: str) -> list[str]:
    return [item.strip() for item in value.split(",") if item.strip()]


class Settings:
    def __init__(self) -> None:
        self.prometheus_url = os.environ.get(
            "SYNERGIA_PROMETHEUS_URL", "http://127.0.0.1:9090"
        ).rstrip("/")
        self.data_dir = Path(os.environ.get("SYNERGIA_DATA_DIR", "./data")).resolve()
        snapshot = os.environ.get("SYNERGIA_QUOTA_SNAPSHOT", "").strip()
        self.quota_snapshot = Path(snapshot).resolve() if snapshot else None
        self.cors_origins = _split(
            os.environ.get(
                "SYNERGIA_CORS_ORIGINS",
                "http://127.0.0.1:5186,http://localhost:5186",
            )
        )
        try:
            self.default_window_days = max(
                1, int(os.environ.get("SYNERGIA_DEFAULT_WINDOW_DAYS", "7"))
            )
        except ValueError:
            self.default_window_days = 7
        self.host = os.environ.get("SYNERGIA_HOST", "127.0.0.1")
        try:
            self.port = int(os.environ.get("SYNERGIA_PORT", "8000"))
        except ValueError:
            self.port = 8000
        self.api_keys = self._parse_keys(os.environ.get("SYNERGIA_API_KEYS", ""))
        # Ingest-only keys for the quota agent, kept separate from admin/viewer
        # keys. Format: "key=email,key2=email2" binds a key to one account;
        # a bare "key" may report any account (admin use only).
        self.reporter_keys = self._parse_reporter_keys(
            os.environ.get("SYNERGIA_REPORTER_KEYS", "")
        )
        try:
            self.quota_stale_seconds = max(
                60, int(os.environ.get("SYNERGIA_QUOTA_STALE_SECONDS", "1800"))
            )
        except ValueError:
            self.quota_stale_seconds = 1800

    @staticmethod
    def _parse_reporter_keys(raw: str) -> dict[str, str]:
        keys: dict[str, str] = {}
        for item in _split(raw):
            key, _, email = item.partition("=")
            key = key.strip()
            if key:
                keys[key] = email.strip().lower()
        return keys

    @staticmethod
    def _parse_keys(raw: str) -> dict[str, str]:
        """Parse "key1:admin,key2:viewer" into {key: role}. Roles limited to admin/viewer."""
        keys: dict[str, str] = {}
        for pair in _split(raw):
            if ":" not in pair:
                continue
            key, _, role = pair.partition(":")
            key, role = key.strip(), role.strip().lower()
            if key and role in ("admin", "viewer"):
                keys[key] = role
        return keys


settings = Settings()
