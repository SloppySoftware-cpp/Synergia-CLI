"""Small database layer: PostgreSQL in deployment, SQLite for tests and pilots.

SQL is written once with `?` placeholders and portable types; the adapter
rewrites placeholders for psycopg. Every id is an application-generated text
id, so no dialect-specific sequences are needed.

URLs:
  postgresql://user:pass@127.0.0.1:5433/synergia   (psycopg 3)
  sqlite:///absolute/path/synergia.db                (or sqlite:///:memory:)
"""
import logging
import sqlite3
import threading
from contextlib import contextmanager

log = logging.getLogger("synergia.db")

SCHEMA_VERSION = 2

# Portable DDL (PostgreSQL and SQLite >= 3.35).
DDL = [
    """CREATE TABLE IF NOT EXISTS schema_meta (
        key TEXT PRIMARY KEY, value TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS employees (
        id TEXT PRIMARY KEY,
        full_name TEXT NOT NULL,
        email TEXT UNIQUE,
        employee_code TEXT,
        team TEXT NOT NULL DEFAULT '',
        subscription_type TEXT NOT NULL DEFAULT '',
        os TEXT NOT NULL DEFAULT '',
        hostname TEXT NOT NULL DEFAULT '',
        consent_status TEXT NOT NULL DEFAULT 'pending',
        consent_at BIGINT,
        disclosure_version TEXT,
        account_uuid TEXT UNIQUE,
        org_id TEXT,
        status TEXT NOT NULL DEFAULT 'registered',
        source TEXT NOT NULL DEFAULT 'registration',
        created_at BIGINT NOT NULL,
        updated_at BIGINT NOT NULL,
        last_quota_at BIGINT,
        last_otel_at BIGINT,
        last_rejection_at BIGINT,
        last_rejection TEXT)""",
    """CREATE TABLE IF NOT EXISTS invitations (
        id TEXT PRIMARY KEY,
        employee_id TEXT NOT NULL,
        token_hash TEXT NOT NULL,
        created_at BIGINT NOT NULL,
        expires_at BIGINT NOT NULL,
        used_at BIGINT,
        revoked_at BIGINT,
        created_by TEXT NOT NULL DEFAULT '',
        downloaded_at BIGINT,
        last_seen_at BIGINT,
        last_seen_ip TEXT NOT NULL DEFAULT '',
        used_hostname TEXT NOT NULL DEFAULT '',
        last_error TEXT NOT NULL DEFAULT '',
        last_error_at BIGINT)""",
    "CREATE INDEX IF NOT EXISTS ix_inv_emp ON invitations (employee_id)",
    """CREATE TABLE IF NOT EXISTS credentials (
        id TEXT PRIMARY KEY,
        employee_id TEXT NOT NULL,
        secret_hash TEXT NOT NULL,
        created_at BIGINT NOT NULL,
        expires_at BIGINT NOT NULL,
        revoked_at BIGINT,
        last_used_at BIGINT,
        rotated_from TEXT)""",
    "CREATE INDEX IF NOT EXISTS ix_cred_emp ON credentials (employee_id)",
    """CREATE TABLE IF NOT EXISTS resources (
        name TEXT PRIMARY KEY,
        ssh_alias TEXT NOT NULL DEFAULT '',
        owner TEXT NOT NULL DEFAULT '',
        team TEXT NOT NULL DEFAULT '',
        notes TEXT NOT NULL DEFAULT '',
        added_at BIGINT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS quota_reports (
        id TEXT PRIMARY KEY,
        email TEXT NOT NULL,
        employee_id TEXT,
        observed_at BIGINT NOT NULL,
        received_at BIGINT NOT NULL,
        submitted_by TEXT NOT NULL,
        payload TEXT NOT NULL)""",
    "CREATE INDEX IF NOT EXISTS ix_qr_email_obs ON quota_reports (email, observed_at)",
    """CREATE TABLE IF NOT EXISTS quota_points (
        report_id TEXT NOT NULL,
        email TEXT NOT NULL,
        observed_at BIGINT NOT NULL,
        kind TEXT NOT NULL,
        percent DOUBLE PRECISION NOT NULL,
        resets_at BIGINT)""",
    "CREATE INDEX IF NOT EXISTS ix_qp_email_obs ON quota_points (email, observed_at)",
    "CREATE INDEX IF NOT EXISTS ix_qp_obs ON quota_points (observed_at)",
    """CREATE TABLE IF NOT EXISTS audit_log (
        id TEXT PRIMARY KEY,
        at BIGINT NOT NULL,
        actor TEXT NOT NULL,
        action TEXT NOT NULL,
        target TEXT NOT NULL DEFAULT '',
        detail TEXT NOT NULL DEFAULT '{}',
        ip TEXT NOT NULL DEFAULT '')""",
    "CREATE INDEX IF NOT EXISTS ix_audit_at ON audit_log (at)",
    """CREATE TABLE IF NOT EXISTS kv (
        key TEXT PRIMARY KEY, value TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS alert_state (
        key TEXT PRIMARY KEY, fired_at BIGINT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS alert_events (
        id TEXT PRIMARY KEY,
        at BIGINT NOT NULL,
        rule TEXT NOT NULL,
        severity TEXT NOT NULL,
        employee_id TEXT,
        email TEXT,
        message TEXT NOT NULL,
        delivered TEXT NOT NULL DEFAULT 'dashboard',
        resolved_at BIGINT)""",
    "CREATE INDEX IF NOT EXISTS ix_alert_at ON alert_events (at)",
]

# In-place upgrades for databases created with an older schema (fresh ones get the DDL above).
UPGRADES = {
    2: [
        "ALTER TABLE invitations ADD COLUMN downloaded_at BIGINT",
        "ALTER TABLE invitations ADD COLUMN last_seen_at BIGINT",
        "ALTER TABLE invitations ADD COLUMN last_seen_ip TEXT NOT NULL DEFAULT ''",
        "ALTER TABLE invitations ADD COLUMN used_hostname TEXT NOT NULL DEFAULT ''",
        "ALTER TABLE invitations ADD COLUMN last_error TEXT NOT NULL DEFAULT ''",
        "ALTER TABLE invitations ADD COLUMN last_error_at BIGINT",
    ],
}


class Database:
    def __init__(self, url: str) -> None:
        self.url = url
        self.kind = "postgres" if url.startswith(("postgresql://", "postgres://")) else "sqlite"
        self._local = threading.local()
        self._lock = threading.RLock()  # serialises SQLite writers within a process
        if self.kind == "sqlite":
            path = url.split("sqlite:///", 1)[-1] if url.startswith("sqlite:///") else url
            self._sqlite_path = path or ":memory:"
            self._shared = None
            if self._sqlite_path == ":memory:":
                # One shared connection, or each thread would see an empty DB.
                self._shared = self._sqlite_connect()

    # --- connections ---
    def _sqlite_connect(self):
        conn = sqlite3.connect(self._sqlite_path, timeout=15, isolation_level=None,
                               check_same_thread=False)
        conn.row_factory = sqlite3.Row
        if self._sqlite_path != ":memory:":
            conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=15000")
        return conn

    def _conn(self):
        if self.kind == "sqlite" and self._shared is not None:
            return self._shared
        conn = getattr(self._local, "conn", None)
        if conn is not None and self.kind == "postgres" and conn.closed:
            conn = None
        if conn is None:
            if self.kind == "postgres":
                import psycopg
                from psycopg.rows import dict_row
                conn = psycopg.connect(self.url, autocommit=True, row_factory=dict_row,
                                       connect_timeout=10)
            else:
                conn = self._sqlite_connect()
            self._local.conn = conn
        return conn

    def _sql(self, sql: str) -> str:
        return sql.replace("?", "%s") if self.kind == "postgres" else sql

    # --- execution ---
    def _exec(self, cur_or_conn, sql, params):
        return cur_or_conn.execute(self._sql(sql), tuple(params))

    def query(self, sql: str, params=()) -> list[dict]:
        with self._lock:
            try:
                cur = self._exec(self._conn(), sql, params)
            except Exception as exc:
                if not self._is_connection_error(exc):
                    raise
                self._reset()
                cur = self._exec(self._conn(), sql, params)
            return [dict(r) for r in cur.fetchall()]

    def one(self, sql: str, params=()):
        rows = self.query(sql, params)
        return rows[0] if rows else None

    def execute(self, sql: str, params=()) -> int:
        with self._lock:
            try:
                cur = self._exec(self._conn(), sql, params)
            except Exception as exc:
                if not self._is_connection_error(exc):
                    raise
                self._reset()
                cur = self._exec(self._conn(), sql, params)
            return cur.rowcount

    @contextmanager
    def tx(self):
        """Atomic block. Yields an object with query/one/execute."""
        with self._lock:
            conn = self._conn()
            if self.kind == "postgres":
                with conn.transaction():
                    yield _Tx(self, conn)
            else:
                conn.execute("BEGIN IMMEDIATE")
                try:
                    yield _Tx(self, conn)
                except BaseException:
                    conn.execute("ROLLBACK")
                    raise
                conn.execute("COMMIT")

    def _is_connection_error(self, exc) -> bool:
        if self.kind != "postgres":
            return False
        import psycopg
        return isinstance(exc, (psycopg.OperationalError, psycopg.InterfaceError))

    def _reset(self):
        conn = getattr(self._local, "conn", None)
        self._local.conn = None
        if conn is not None and conn is not self._shared:
            try:
                conn.close()
            except Exception:
                pass

    # --- schema ---
    def migrate(self) -> None:
        with self.tx() as t:
            for stmt in DDL:
                t.execute(stmt)
            row = t.one("SELECT value FROM schema_meta WHERE key = 'version'")
            if row is None:
                t.execute("INSERT INTO schema_meta (key, value) VALUES ('version', ?)",
                          (str(SCHEMA_VERSION),))
            else:
                current = int(row["value"])
                for version in range(current + 1, SCHEMA_VERSION + 1):
                    for stmt in UPGRADES.get(version, []):
                        t.execute(stmt)
                    log.info("Database upgraded to schema v%s.", version)
                if current < SCHEMA_VERSION:
                    t.execute("UPDATE schema_meta SET value = ? WHERE key = 'version'", (str(SCHEMA_VERSION),))
        log.info("Database ready (%s, schema v%s).", self.kind, SCHEMA_VERSION)

    def ping(self) -> bool:
        try:
            self.query("SELECT 1 AS ok")
            return True
        except Exception:
            return False


class _Tx:
    def __init__(self, db: Database, conn) -> None:
        self._db, self._conn = db, conn

    def query(self, sql, params=()):
        return [dict(r) for r in self._db._exec(self._conn, sql, params).fetchall()]

    def one(self, sql, params=()):
        rows = self.query(sql, params)
        return rows[0] if rows else None

    def execute(self, sql, params=()):
        return self._db._exec(self._conn, sql, params).rowcount
