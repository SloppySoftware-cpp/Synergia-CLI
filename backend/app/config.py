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

        # --- Phase 3: enrollment, database, gateway, alerts ---
        self.env = os.environ.get("SYNERGIA_ENV", "development").strip().lower()
        self.production = self.env == "production"
        self.database_url = os.environ.get("SYNERGIA_DATABASE_URL", "").strip() or (
            "sqlite:///" + str(self.data_dir / "synergia.db")
        )
        self.secret_pepper = self._pepper()
        self.org_id = os.environ.get("SYNERGIA_ORG_ID", "").strip()
        self.allowed_email_domains = [d.lower().lstrip("@") for d in _split(
            os.environ.get("SYNERGIA_ALLOWED_EMAIL_DOMAINS", ""))]
        self.invite_ttl_hours = self._int("SYNERGIA_INVITE_TTL_HOURS", 24, 1, 168)
        self.credential_ttl_days = self._int("SYNERGIA_CREDENTIAL_TTL_DAYS", 180, 1, 730)
        self.quota_retention_days = self._int("SYNERGIA_QUOTA_RETENTION_DAYS", 90, 1, 3650)
        self.audit_retention_days = self._int("SYNERGIA_AUDIT_RETENTION_DAYS", 365, 30, 3650)
        # URL employees' machines use to reach the ingestion gateway. In the
        # SSH-tunnel pilot this is the client-side end of the tunnel.
        self.public_ingest_url = os.environ.get(
            "SYNERGIA_PUBLIC_INGEST_URL", "http://127.0.0.1:8787").rstrip("/")
        # Public certificate employees' installers pin for public_ingest_url (pilot
        # self-signed gateway certificate). Empty when the certificate is issued by a CA
        # that employee machines already trust.
        self.ingest_trust_file = os.environ.get("SYNERGIA_INGEST_TRUST_FILE", "").strip()
        # Approved office networks for employee machines (gateway.env, written by
        # deploy/provision-server.sh). Read here for readiness checks and installer diagnostics.
        self.gateway_allowed_cidrs = [c.strip() for c in
                                      os.environ.get("SYNERGIA_GATEWAY_ALLOWED_CIDRS", "").split(",") if c.strip()]
        self.provision_state_file = os.environ.get(
            "SYNERGIA_PROVISION_STATE", os.path.expanduser("~/.config/synergia/provision-state.json"))
        self.gateway_internal_url = os.environ.get(
            "SYNERGIA_GATEWAY_INTERNAL_URL", "http://127.0.0.1:8787").rstrip("/")
        self.collector_otlp_url = os.environ.get(
            "SYNERGIA_COLLECTOR_OTLP_URL", "http://127.0.0.1:4318").rstrip("/")
        self.ntfy_token = os.environ.get("SYNERGIA_NOTIFY_TOKEN", "").strip()
        self.alerts_enabled = os.environ.get("SYNERGIA_ALERTS", "1") != "0"
        self.trust_proxy = os.environ.get("SYNERGIA_TRUST_PROXY", "0") == "1"

    def _pepper(self) -> str:
        val = os.environ.get("SYNERGIA_SECRET_PEPPER", "").strip()
        if val:
            return val
        if self.production:
            raise RuntimeError("SYNERGIA_SECRET_PEPPER must be set when SYNERGIA_ENV=production.")
        # Development: a random pepper persisted next to the data, mode 600.
        path = self.data_dir / ".pepper"
        try:
            if path.exists():
                return path.read_text().strip()
            import secrets
            self.data_dir.mkdir(parents=True, exist_ok=True)
            value = secrets.token_urlsafe(32)
            path.write_text(value)
            path.chmod(0o600)
            return value
        except OSError:
            return "development-only-pepper"

    @staticmethod
    def _int(name: str, default: int, lo: int, hi: int) -> int:
        try:
            return min(hi, max(lo, int(os.environ.get(name, str(default)))))
        except ValueError:
            return default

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
