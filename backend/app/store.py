"""JSON-backed store for enrolled users and resource inventory.

Deliberately dependency-light for the pilot. It holds inventory metadata only:
labels, teams, account UUIDs, SSH aliases. It never stores passwords, Claude
tokens, or API keys. For production, swap this for PostgreSQL (the INGSOL
standard DB) behind the same method surface; the API above does not change.
"""
import json
import logging
import threading
import time
from pathlib import Path

log = logging.getLogger("synergia.store")


class Store:
    def __init__(self, data_dir: Path) -> None:
        self.dir = data_dir
        self.dir.mkdir(parents=True, exist_ok=True)
        self.users_path = self.dir / "users.json"
        self.resources_path = self.dir / "resources.json"
        self.quota_path = self.dir / "quota.json"
        self._lock = threading.Lock()

    def _read(self, path: Path) -> list[dict]:
        if not path.exists():
            return []
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return data if isinstance(data, list) else []
        except (OSError, ValueError):
            log.warning("Could not read %s; treating as empty.", path.name)
            return []

    def _write(self, path: Path, records: list[dict]) -> None:
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(json.dumps(records, indent=2), encoding="utf-8")
        tmp.replace(path)

    # --- users (enrollment / account mapping) ---
    def list_users(self) -> list[dict]:
        return self._read(self.users_path)

    def user_map(self) -> dict[str, dict]:
        return {u["account_uuid"]: u for u in self.list_users() if u.get("account_uuid")}

    def add_user(self, record: dict) -> dict:
        with self._lock:
            users = self._read(self.users_path)
            uuid = record["account_uuid"]
            entry = {
                "account_uuid": uuid,
                "label": record.get("label") or uuid,
                "team": record.get("team") or "",
                "email": record.get("email") or "",
                "enrolled_at": int(time.time()),
            }
            users = [u for u in users if u.get("account_uuid") != uuid]
            users.append(entry)
            self._write(self.users_path, users)
            return entry

    def remove_user(self, account_uuid: str) -> bool:
        with self._lock:
            users = self._read(self.users_path)
            kept = [u for u in users if u.get("account_uuid") != account_uuid]
            if len(kept) == len(users):
                return False
            self._write(self.users_path, kept)
            return True

    # --- resources (compute inventory) ---
    def list_resources(self) -> list[dict]:
        return self._read(self.resources_path)

    def add_resource(self, record: dict) -> dict:
        with self._lock:
            resources = self._read(self.resources_path)
            name = record["name"]
            entry = {
                "name": name,
                "ssh_alias": record.get("ssh_alias") or "",
                "owner": record.get("owner") or "",
                "team": record.get("team") or "",
                "notes": record.get("notes") or "",
                "added_at": int(time.time()),
            }
            resources = [r for r in resources if r.get("name") != name]
            resources.append(entry)
            self._write(self.resources_path, resources)
            return entry

    # --- actual subscription quota (from the quota agent) ---
    QUOTA_HISTORY = 288  # ~3 days at a 15-minute cadence

    def _read_quota(self) -> dict:
        if not self.quota_path.exists():
            return {}
        try:
            data = json.loads(self.quota_path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            log.warning("Could not read quota.json; treating as empty.")
            return {}

    def add_quota_observation(self, obs: dict, submitted_by: str) -> dict:
        """Store the latest observation per account email, plus bounded history."""
        email = obs["subject"]["email"]
        with self._lock:
            data = self._read_quota()
            entry = data.get(email) or {"history": []}
            latest = dict(obs, received_at=int(time.time()), submitted_by=submitted_by)
            # Ignore out-of-order observations (older than what we already hold).
            prev = entry.get("latest")
            if prev and prev.get("observed_at", 0) > obs["observed_at"]:
                return prev
            entry["latest"] = latest
            point = {"observed_at": obs["observed_at"],
                     "limits": [{"kind": l["kind"], "percent": l["percent"], "resets_at": l.get("resets_at")}
                                for l in obs["limits"]]}
            entry["history"] = (entry.get("history") or [])[-(self.QUOTA_HISTORY - 1):] + [point]
            data[email] = entry
            tmp = self.quota_path.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(data), encoding="utf-8")
            tmp.replace(self.quota_path)
            return latest

    def quota_entries(self) -> dict:
        return self._read_quota()
