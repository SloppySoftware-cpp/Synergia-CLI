"""Persistent store: employees, enrollment, credentials, resources, quota history, audit.

Backed by PostgreSQL (deployment) or SQLite (tests/pilot) through app.db. It
holds inventory and enrollment metadata and HMACs of credentials only; it never
stores Claude passwords, OAuth tokens, cookies, prompts or SSH passwords.

The legacy method surface (list_users, add_user, list_resources,
add_quota_observation, quota_entries, ...) is unchanged, so the existing API
endpoints keep working. On first start, data from the old JSON store
(users.json, resources.json, quota.json) is imported once.
"""
import json
import logging
import time
from pathlib import Path

from . import security
from .db import Database

log = logging.getLogger("synergia.store")

ACTIVE_STATES = ("registered", "invited", "active", "mapped")


def _now() -> int:
    return int(time.time())


class Store:
    QUOTA_HISTORY = 288  # points returned per account by quota_entries()

    def __init__(self, data_dir: Path, database_url: str | None = None) -> None:
        self.dir = data_dir
        self.dir.mkdir(parents=True, exist_ok=True)
        self.db = Database(database_url or f"sqlite:///{self.dir / 'synergia.db'}")
        self.db.migrate()
        self._import_json_once()

    # ------------------------------------------------------------------ JSON import
    def _import_json_once(self) -> None:
        if self.kv_get("json_imported"):
            return
        imported = {"users": 0, "resources": 0, "quota": 0}
        users = self._read_json(self.dir / "users.json", list)
        for u in users:
            if u.get("account_uuid"):
                self.add_user(u, actor="migration")
                imported["users"] += 1
        for r in self._read_json(self.dir / "resources.json", list):
            if r.get("name"):
                self.add_resource(r)
                imported["resources"] += 1
        quota = self._read_json(self.dir / "quota.json", dict)
        for email, entry in quota.items():
            latest = (entry or {}).get("latest")
            if isinstance(latest, dict) and latest.get("subject"):
                self.add_quota_observation(latest, latest.get("submitted_by") or "migration")
                imported["quota"] += 1
        self.kv_set("json_imported", {"at": _now(), **imported})
        if any(imported.values()):
            log.info("Imported legacy JSON store: %s", imported)
            self.audit("migration", "store.json_import", detail=imported)

    @staticmethod
    def _read_json(path: Path, kind):
        if not path.exists():
            return kind()
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return data if isinstance(data, kind) else kind()
        except (OSError, ValueError):
            log.warning("Could not read %s; skipped.", path.name)
            return kind()

    # ------------------------------------------------------------------ kv / audit
    def kv_get(self, key: str, default=None):
        row = self.db.one("SELECT value FROM kv WHERE key = ?", (key,))
        return json.loads(row["value"]) if row else default

    def kv_set(self, key: str, value) -> None:
        self.db.execute(
            "INSERT INTO kv (key, value) VALUES (?, ?) "
            "ON CONFLICT (key) DO UPDATE SET value = excluded.value",
            (key, json.dumps(value)),
        )

    def audit(self, actor: str, action: str, target: str = "", detail: dict | None = None,
              ip: str = "") -> None:
        try:
            self.db.execute(
                "INSERT INTO audit_log (id, at, actor, action, target, detail, ip) VALUES (?,?,?,?,?,?,?)",
                (security.new_id(), _now(), actor[:80], action[:80], str(target)[:200],
                 json.dumps(detail or {})[:4000], ip[:64]),
            )
        except Exception:  # auditing must never break the request path
            log.exception("audit write failed")

    def audit_entries(self, limit: int = 200, target: str | None = None, action: str | None = None,
                      since: int | None = None) -> list[dict]:
        if action:
            rows = self.db.query("SELECT * FROM audit_log WHERE action = ? AND at >= ? ORDER BY at DESC LIMIT ?",
                                 (action, since or 0, limit))
        elif target:
            rows = self.db.query("SELECT * FROM audit_log WHERE target = ? ORDER BY at DESC LIMIT ?",
                                 (target, limit))
        else:
            rows = self.db.query("SELECT * FROM audit_log ORDER BY at DESC LIMIT ?", (limit,))
        for r in rows:
            try:
                r["detail"] = json.loads(r["detail"])
            except ValueError:
                r["detail"] = {}
        return rows

    # ------------------------------------------------------------------ employees
    def get_employee(self, emp_id: str) -> dict | None:
        return self.db.one("SELECT * FROM employees WHERE id = ?", (emp_id,))

    def employee_by_email(self, email: str) -> dict | None:
        return self.db.one("SELECT * FROM employees WHERE email = ?", (email.lower(),))

    def employee_by_uuid(self, uuid: str) -> dict | None:
        return self.db.one("SELECT * FROM employees WHERE account_uuid = ?", (uuid,))

    def list_employees(self, include_offboarded: bool = False) -> list[dict]:
        if include_offboarded:
            return self.db.query("SELECT * FROM employees ORDER BY full_name")
        return self.db.query("SELECT * FROM employees WHERE status <> 'offboarded' ORDER BY full_name")

    def create_employee(self, rec: dict, actor: str) -> dict:
        now = _now()
        emp_id = "emp_" + security.new_id(12)
        self.db.execute(
            "INSERT INTO employees (id, full_name, email, employee_code, team, subscription_type, os, "
            "hostname, consent_status, account_uuid, status, source, created_at, updated_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (emp_id, rec["full_name"], rec["email"], rec.get("employee_code") or None,
             rec.get("team") or "", rec.get("subscription_type") or "", rec.get("os") or "",
             rec.get("hostname") or "", rec.get("consent_status") or "pending",
             rec.get("account_uuid") or None, "registered", rec.get("source") or "registration",
             now, now),
        )
        self.audit(actor, "employee.register", emp_id, {"team": rec.get("team") or ""})
        return self.get_employee(emp_id)

    _EDITABLE = ("full_name", "employee_code", "team", "subscription_type", "os", "hostname",
                 "consent_status", "account_uuid")

    def update_employee(self, emp_id: str, changes: dict, actor: str) -> dict | None:
        fields = {k: v for k, v in changes.items() if k in self._EDITABLE}
        if fields:
            sets = ", ".join(f"{k} = ?" for k in fields)
            self.db.execute(f"UPDATE employees SET {sets}, updated_at = ? WHERE id = ?",
                            (*[(v if v != "" or k not in ("account_uuid", "employee_code") else None)
                               for k, v in fields.items()], _now(), emp_id))
            self.audit(actor, "employee.update", emp_id, {"fields": sorted(fields)})
        return self.get_employee(emp_id)

    def set_employee_status(self, emp_id: str, status: str) -> None:
        self.db.execute("UPDATE employees SET status = ?, updated_at = ? WHERE id = ?",
                        (status, _now(), emp_id))

    def touch_employee(self, emp_id: str, field: str, at: int | None = None) -> None:
        assert field in ("last_quota_at", "last_otel_at")
        self.db.execute(f"UPDATE employees SET {field} = ? WHERE id = ?", (at or _now(), emp_id))

    def record_rejection(self, emp_id: str, reason: str) -> None:
        self.db.execute("UPDATE employees SET last_rejection_at = ?, last_rejection = ? WHERE id = ?",
                        (_now(), reason[:200], emp_id))

    def bind_account_uuid(self, emp_id: str, uuid: str) -> bool:
        """Bind on first use. False if the UUID already belongs to someone else."""
        other = self.employee_by_uuid(uuid)
        if other and other["id"] != emp_id:
            return False
        n = self.db.execute(
            "UPDATE employees SET account_uuid = ?, updated_at = ? WHERE id = ? AND account_uuid IS NULL",
            (uuid, _now(), emp_id))
        if n:
            self.audit("gateway", "employee.account_uuid_bound", emp_id, {"uuid_prefix": uuid[:8]})
        return True

    def offboard_employee(self, emp_id: str, actor: str, purge_history: bool) -> dict | None:
        emp = self.get_employee(emp_id)
        if not emp:
            return None
        now = _now()
        with self.db.tx() as t:
            t.execute("UPDATE credentials SET revoked_at = ? WHERE employee_id = ? AND revoked_at IS NULL",
                      (now, emp_id))
            t.execute("UPDATE invitations SET revoked_at = ? WHERE employee_id = ? AND used_at IS NULL "
                      "AND revoked_at IS NULL", (now, emp_id))
            if purge_history and emp.get("email"):
                t.execute("DELETE FROM quota_points WHERE email = ?", (emp["email"],))
                t.execute("DELETE FROM quota_reports WHERE email = ?", (emp["email"],))
                t.execute("DELETE FROM alert_events WHERE employee_id = ? OR email = ?", (emp_id, emp["email"]))
            # Free the email and UUID so the person can be re-registered later.
            t.execute("UPDATE employees SET status = 'offboarded', account_uuid = NULL, "
                      "email = NULL, updated_at = ? WHERE id = ?", (now, emp_id))
        self.audit(actor, "employee.offboard", emp_id, {"purged_history": purge_history})
        return self.get_employee(emp_id)

    # ------------------------------------------------------------------ invitations
    def create_invitation(self, emp_id: str, ttl_hours: int, actor: str) -> tuple[str, dict]:
        now = _now()
        token, tid, h = security.make_token("enr")
        with self.db.tx() as t:
            # Only one live invitation per employee: regenerate revokes the old one.
            t.execute("UPDATE invitations SET revoked_at = ? WHERE employee_id = ? AND used_at IS NULL "
                      "AND revoked_at IS NULL", (now, emp_id))
            t.execute("INSERT INTO invitations (id, employee_id, token_hash, created_at, expires_at, created_by) "
                      "VALUES (?,?,?,?,?,?)", (tid, emp_id, h, now, now + ttl_hours * 3600, actor))
            t.execute("UPDATE employees SET status = CASE WHEN status IN ('registered','revoked','mapped') "
                      "THEN 'invited' ELSE status END, updated_at = ? WHERE id = ?", (now, emp_id))
        self.audit(actor, "invitation.create", emp_id, {"invitation": tid, "ttl_hours": ttl_hours})
        return token, self.db.one("SELECT * FROM invitations WHERE id = ?", (tid,))

    def latest_invitation(self, emp_id: str) -> dict | None:
        return self.db.one("SELECT id, created_at, expires_at, used_at, revoked_at, downloaded_at, last_seen_at, "
                           "last_seen_ip, last_error, last_error_at FROM invitations "
                           "WHERE employee_id = ? ORDER BY created_at DESC LIMIT 1", (emp_id,))

    def find_invitation(self, token: str) -> dict | None:
        """The invitation a token belongs to, in any state (None if unknown or wrong secret)."""
        parsed = security.parse_token(token, "enr")
        if not parsed:
            return None
        tid, secret = parsed
        inv = self.db.one("SELECT * FROM invitations WHERE id = ?", (tid,))
        return inv if inv and security.secret_matches(secret, inv["token_hash"]) else None

    def note_invitation(self, inv_id: str, *, downloaded: bool = False, seen_ip: str | None = None,
                        error: str | None = None) -> None:
        """Record enrollment progress for the admin dashboard."""
        now = _now()
        if downloaded:
            self.db.execute("UPDATE invitations SET downloaded_at = ? WHERE id = ?", (now, inv_id))
        if seen_ip is not None:
            self.db.execute("UPDATE invitations SET last_seen_at = ?, last_seen_ip = ? WHERE id = ?",
                            (now, seen_ip[:64], inv_id))
        if error is not None:
            self.db.execute("UPDATE invitations SET last_error = ?, last_error_at = ? WHERE id = ?",
                            (error[:120], now if error else None, inv_id))

    def redeem_invitation(self, token: str) -> tuple[dict | None, str]:
        """Validate an enrollment token. Returns (invitation, reason). Does not consume."""
        parsed = security.parse_token(token, "enr")
        if not parsed:
            return None, "malformed"
        tid, secret = parsed
        inv = self.db.one("SELECT * FROM invitations WHERE id = ?", (tid,))
        if not inv or not security.secret_matches(secret, inv["token_hash"]):
            return None, "unknown"
        if inv["revoked_at"]:
            return None, "revoked"
        if inv["used_at"]:
            return None, "used"
        if inv["expires_at"] < _now():
            return None, "expired"
        return inv, "ok"

    def consume_invitation_and_issue(self, inv: dict, ttl_days: int, enrollment: dict) -> tuple[str, dict]:
        """Atomically mark the invitation used and issue a new reporter credential."""
        now = _now()
        token, cid, h = security.make_token("rep")
        with self.db.tx() as t:
            n = t.execute("UPDATE invitations SET used_at = ?, used_hostname = ?, last_error = '' "
                          "WHERE id = ? AND used_at IS NULL AND revoked_at IS NULL",
                          (now, (enrollment.get("hostname") or "")[:63], inv["id"]))
            if n != 1:
                raise ValueError("Invitation already used.")
            # Re-enrollment replaces any earlier credential for this employee.
            t.execute("UPDATE credentials SET revoked_at = ? WHERE employee_id = ? AND revoked_at IS NULL",
                      (now, inv["employee_id"]))
            t.execute("INSERT INTO credentials (id, employee_id, secret_hash, created_at, expires_at) "
                      "VALUES (?,?,?,?,?)", (cid, inv["employee_id"], h, now, now + ttl_days * 86400))
            t.execute(
                "UPDATE employees SET status = 'active', consent_status = 'granted', consent_at = ?, "
                "disclosure_version = ?, org_id = ?, subscription_type = ?, "
                "os = CASE WHEN os = '' THEN ? ELSE os END, "
                "hostname = CASE WHEN hostname = '' THEN ? ELSE hostname END, updated_at = ? WHERE id = ?",
                (now, enrollment.get("disclosure_version") or "", enrollment.get("org_id") or "",
                 enrollment.get("subscription_type") or "", enrollment.get("os") or "",
                 enrollment.get("hostname") or "", now, inv["employee_id"]),
            )
        return token, self.db.one("SELECT id, employee_id, created_at, expires_at FROM credentials WHERE id = ?",
                                  (cid,))

    def reissue_after_retry(self, inv: dict, ttl_days: int, window_s: int, hostname: str) -> tuple[str, dict] | None:
        """Safe retry: the same computer re-sends a just-used token (e.g. the response was lost).

        Only within `window_s` of first use, from the same hostname, while the employee is active.
        The earlier credential (never received) is revoked and a fresh one issued.
        """
        now = _now()
        if (not inv.get("used_at") or inv.get("revoked_at") or now - inv["used_at"] > window_s
                or not hostname or (inv.get("used_hostname") or "") != hostname[:63]):
            return None
        emp = self.get_employee(inv["employee_id"])
        if not emp or emp["status"] != "active":
            return None
        token, cid, h = security.make_token("rep")
        with self.db.tx() as t:
            t.execute("UPDATE credentials SET revoked_at = ? WHERE employee_id = ? AND revoked_at IS NULL",
                      (now, inv["employee_id"]))
            t.execute("INSERT INTO credentials (id, employee_id, secret_hash, created_at, expires_at) "
                      "VALUES (?,?,?,?,?)", (cid, inv["employee_id"], h, now, now + ttl_days * 86400))
        return token, self.db.one("SELECT id, employee_id, created_at, expires_at FROM credentials WHERE id = ?",
                                  (cid,))

    # ------------------------------------------------------------------ credentials
    def authenticate_reporter(self, token: str) -> tuple[dict | None, dict | None, str]:
        """Return (credential, employee, reason) for a presented reporter token."""
        parsed = security.parse_token(token, "rep")
        if not parsed:
            return None, None, "malformed"
        cid, secret = parsed
        cred = self.db.one("SELECT * FROM credentials WHERE id = ?", (cid,))
        if not cred or not security.secret_matches(secret, cred["secret_hash"]):
            return None, None, "unknown"
        now = _now()
        if cred["revoked_at"] and cred["revoked_at"] <= now:
            return cred, None, "revoked"
        if cred["expires_at"] <= now:
            return cred, None, "expired"
        emp = self.get_employee(cred["employee_id"])
        if not emp or emp["status"] in ("offboarded", "revoked"):
            return cred, None, "employee_inactive"
        if not cred["last_used_at"] or now - cred["last_used_at"] > 60:
            self.db.execute("UPDATE credentials SET last_used_at = ? WHERE id = ?", (now, cid))
        return cred, emp, "ok"

    def rotate_credential(self, cred: dict, ttl_days: int, grace_s: int = 600) -> tuple[str, dict]:
        now = _now()
        token, cid, h = security.make_token("rep")
        with self.db.tx() as t:
            # The old credential stays valid for a short grace period so a client
            # that fails to persist the new one can retry.
            t.execute("UPDATE credentials SET revoked_at = ? WHERE id = ? AND (revoked_at IS NULL OR revoked_at > ?)",
                      (now + grace_s, cred["id"], now + grace_s))
            t.execute("INSERT INTO credentials (id, employee_id, secret_hash, created_at, expires_at, rotated_from) "
                      "VALUES (?,?,?,?,?,?)", (cid, cred["employee_id"], h, now, now + ttl_days * 86400, cred["id"]))
        self.audit("reporter", "credential.rotate", cred["employee_id"], {"from": cred["id"], "to": cid})
        return token, self.db.one("SELECT id, employee_id, created_at, expires_at FROM credentials WHERE id = ?",
                                  (cid,))

    def revoke_credentials(self, emp_id: str, actor: str, reason: str = "") -> int:
        now = _now()
        n = self.db.execute("UPDATE credentials SET revoked_at = ? WHERE employee_id = ? AND "
                            "(revoked_at IS NULL OR revoked_at > ?)", (now, emp_id, now))
        self.db.execute("UPDATE invitations SET revoked_at = ? WHERE employee_id = ? AND used_at IS NULL "
                        "AND revoked_at IS NULL", (now, emp_id))
        self.db.execute("UPDATE employees SET status = 'revoked', updated_at = ? WHERE id = ? "
                        "AND status <> 'offboarded'", (now, emp_id))
        self.audit(actor, "credential.revoke_all", emp_id, {"count": n, "reason": reason[:120]})
        return n

    def active_credential(self, emp_id: str) -> dict | None:
        now = _now()
        return self.db.one(
            "SELECT id, created_at, expires_at, last_used_at, revoked_at FROM credentials WHERE employee_id = ? "
            "AND (revoked_at IS NULL OR revoked_at > ?) AND expires_at > ? ORDER BY created_at DESC LIMIT 1",
            (emp_id, now, now))

    # ------------------------------------------------------------------ legacy users API
    def list_users(self) -> list[dict]:
        rows = self.db.query("SELECT account_uuid, full_name, team, email, created_at FROM employees "
                             "WHERE account_uuid IS NOT NULL AND status <> 'offboarded'")
        return [{"account_uuid": r["account_uuid"], "label": r["full_name"], "team": r["team"],
                 "email": r["email"] or "", "enrolled_at": r["created_at"]} for r in rows]

    def user_map(self) -> dict[str, dict]:
        return {u["account_uuid"]: u for u in self.list_users()}

    def add_user(self, record: dict, actor: str = "admin") -> dict:
        """Legacy mapping of a telemetry account UUID to a label (POST /api/users)."""
        uuid = record["account_uuid"]
        label = record.get("label") or uuid
        email = (record.get("email") or "").strip().lower() or None
        existing = self.employee_by_uuid(uuid) or (self.employee_by_email(email) if email else None)
        now = _now()
        if existing:
            self.db.execute(
                "UPDATE employees SET account_uuid = ?, full_name = ?, team = ?, "
                "email = COALESCE(email, ?), updated_at = ? WHERE id = ?",
                (uuid, label, record.get("team") or existing["team"], email, now, existing["id"]))
            emp_id = existing["id"]
        else:
            emp_id = "emp_" + security.new_id(12)
            self.db.execute(
                "INSERT INTO employees (id, full_name, email, team, account_uuid, status, source, "
                "created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?)",
                (emp_id, label, email, record.get("team") or "", uuid, "mapped", "legacy_mapping", now, now))
        self.audit(actor, "user.map", emp_id, {"uuid_prefix": uuid[:8]})
        return {"account_uuid": uuid, "label": label, "team": record.get("team") or "",
                "email": email or "", "enrolled_at": now}

    def remove_user(self, account_uuid: str, actor: str = "admin") -> bool:
        emp = self.employee_by_uuid(account_uuid)
        if not emp:
            return False
        if emp["source"] == "legacy_mapping" and emp["status"] == "mapped":
            self.db.execute("DELETE FROM employees WHERE id = ?", (emp["id"],))
        else:
            self.db.execute("UPDATE employees SET account_uuid = NULL, updated_at = ? WHERE id = ?",
                            (_now(), emp["id"]))
        self.audit(actor, "user.unmap", emp["id"], {"uuid_prefix": account_uuid[:8]})
        return True

    # ------------------------------------------------------------------ resources
    def list_resources(self) -> list[dict]:
        return self.db.query("SELECT name, ssh_alias, owner, team, notes, added_at FROM resources ORDER BY name")

    def add_resource(self, record: dict) -> dict:
        entry = {
            "name": record["name"],
            "ssh_alias": record.get("ssh_alias") or "",
            "owner": record.get("owner") or "",
            "team": record.get("team") or "",
            "notes": record.get("notes") or "",
            "added_at": _now(),
        }
        self.db.execute(
            "INSERT INTO resources (name, ssh_alias, owner, team, notes, added_at) VALUES (?,?,?,?,?,?) "
            "ON CONFLICT (name) DO UPDATE SET ssh_alias = excluded.ssh_alias, owner = excluded.owner, "
            "team = excluded.team, notes = excluded.notes, added_at = excluded.added_at",
            tuple(entry.values()))
        return entry

    # ------------------------------------------------------------------ quota
    def add_quota_observation(self, obs: dict, submitted_by: str, employee_id: str | None = None) -> dict:
        """Store an observation. Older-than-latest observations are kept as history only."""
        email = obs["subject"]["email"]
        now = _now()
        rid = "q_" + security.new_id(16)
        payload = {k: obs.get(k) for k in ("schema", "source", "observed_at", "subject", "limits", "extra_usage")}
        with self.db.tx() as t:
            dup = t.one("SELECT id FROM quota_reports WHERE email = ? AND observed_at = ?", (email, obs["observed_at"]))
            if dup:
                return {**payload, "received_at": now, "submitted_by": submitted_by, "duplicate": True}
            t.execute("INSERT INTO quota_reports (id, email, employee_id, observed_at, received_at, submitted_by, payload) "
                      "VALUES (?,?,?,?,?,?,?)",
                      (rid, email, employee_id, obs["observed_at"], now, submitted_by, json.dumps(payload)))
            for lim in obs.get("limits") or []:
                t.execute("INSERT INTO quota_points (report_id, email, observed_at, kind, percent, resets_at) "
                          "VALUES (?,?,?,?,?,?)",
                          (rid, email, obs["observed_at"], lim["kind"], float(lim["percent"]), lim.get("resets_at")))
        return {**payload, "received_at": now, "submitted_by": submitted_by}

    def _latest_reports(self) -> list[dict]:
        return self.db.query(
            "SELECT r.* FROM quota_reports r JOIN (SELECT email, MAX(observed_at) AS m FROM quota_reports "
            "GROUP BY email) x ON r.email = x.email AND r.observed_at = x.m")

    def quota_entries(self) -> dict:
        """{email: {"latest": {...}, "history": [...]}} - the shape /api/quota expects."""
        out = {}
        for r in self._latest_reports():
            latest = json.loads(r["payload"])
            latest.update(received_at=r["received_at"], submitted_by=r["submitted_by"],
                          employee_id=r["employee_id"])
            out[r["email"]] = {"latest": latest, "history": self.quota_history(r["email"], limit=self.QUOTA_HISTORY)}
        return out

    def quota_history(self, email: str, since: int | None = None, limit: int = 5000) -> list[dict]:
        rows = self.db.query(
            "SELECT observed_at, kind, percent, resets_at FROM quota_points WHERE email = ? AND observed_at >= ? "
            "ORDER BY observed_at DESC LIMIT ?", (email, since or 0, limit * 4))
        by_t: dict[int, dict] = {}
        for r in rows:
            p = by_t.setdefault(r["observed_at"], {"observed_at": r["observed_at"], "limits": []})
            p["limits"].append({"kind": r["kind"], "percent": r["percent"], "resets_at": r["resets_at"]})
        return sorted(by_t.values(), key=lambda p: p["observed_at"])[-limit:]

    def quota_points_since(self, since: int) -> list[dict]:
        return self.db.query("SELECT email, observed_at, kind, percent, resets_at FROM quota_points "
                             "WHERE observed_at >= ? ORDER BY observed_at", (since,))

    # ------------------------------------------------------------------ alerts
    def alert_fired(self, key: str) -> int | None:
        row = self.db.one("SELECT fired_at FROM alert_state WHERE key = ?", (key,))
        return row["fired_at"] if row else None

    def mark_alert(self, key: str) -> None:
        self.db.execute("INSERT INTO alert_state (key, fired_at) VALUES (?, ?) "
                        "ON CONFLICT (key) DO UPDATE SET fired_at = excluded.fired_at", (key, _now()))

    def add_alert_event(self, rule: str, severity: str, message: str, employee_id=None, email=None,
                        delivered: str = "dashboard") -> str:
        aid = "al_" + security.new_id(14)
        self.db.execute("INSERT INTO alert_events (id, at, rule, severity, employee_id, email, message, delivered) "
                        "VALUES (?,?,?,?,?,?,?,?)", (aid, _now(), rule, severity, employee_id, email, message, delivered))
        return aid

    def set_alert_delivery(self, aid: str, delivered: str) -> None:
        self.db.execute("UPDATE alert_events SET delivered = ? WHERE id = ?", (delivered[:60], aid))

    def alert_events(self, since: int, limit: int = 300) -> list[dict]:
        return self.db.query("SELECT * FROM alert_events WHERE at >= ? ORDER BY at DESC LIMIT ?", (since, limit))

    # ------------------------------------------------------------------ retention
    def prune(self, quota_days: int, audit_days: int) -> dict:
        now = _now()
        q_cut, a_cut = now - quota_days * 86400, now - audit_days * 86400
        with self.db.tx() as t:
            # Keep each account's latest report even when it is older than retention.
            keep = [r["id"] for r in t.query(
                "SELECT r.id FROM quota_reports r JOIN (SELECT email, MAX(observed_at) AS m FROM quota_reports "
                "GROUP BY email) x ON r.email = x.email AND r.observed_at = x.m")]
            marks = ",".join("?" * len(keep)) or "''"
            p = t.execute(f"DELETE FROM quota_points WHERE observed_at < ? AND report_id NOT IN ({marks})",
                          (q_cut, *keep))
            r = t.execute(f"DELETE FROM quota_reports WHERE observed_at < ? AND id NOT IN ({marks})", (q_cut, *keep))
            a = t.execute("DELETE FROM audit_log WHERE at < ?", (a_cut,))
            e = t.execute("DELETE FROM alert_events WHERE at < ?", (q_cut,))
        return {"quota_points": p, "quota_reports": r, "audit": a, "alerts": e}
