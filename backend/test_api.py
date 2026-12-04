"""Offline API tests: auth, RBAC, validation, and Unknown-vs-zero handling.

Prometheus is mocked, so this runs without the telemetry stack:
    cd backend && .venv/bin/python test_api.py
"""
import os

os.environ.setdefault("SYNERGIA_API_KEYS", "adminkey:admin,viewerkey:viewer")
os.environ.setdefault("SYNERGIA_DATA_DIR", "/tmp/synergia-test-data")
os.environ.setdefault("SYNERGIA_PROMETHEUS_URL", "http://127.0.0.1:9090")
os.environ.setdefault("SYNERGIA_REPORTER_KEYS", "repkey=alice@example.com,openkey")

import time

import shutil

shutil.rmtree("/tmp/synergia-test-data", ignore_errors=True)

from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402

V = {"X-API-Key": "viewerkey"}
A = {"X-API-Key": "adminkey"}


class FakeProm:
    """Returns one series for token/cost/session queries, empty for the rest."""
    async def query(self, expr, time=None):
        if "claude_code_token_usage" in expr and "user_account_uuid" in expr:
            return [{"metric": {"user_account_uuid": "uuid-1"}, "value": [0, "100"]}]
        if "claude_code_token_usage" in expr:
            return [{"metric": {}, "value": [0, "100"]}]
        if "claude_code_cost_usage" in expr:
            return [{"metric": {}, "value": [0, "1.5"]}]
        if "session_count" in expr:
            return [{"metric": {"user_account_uuid": "uuid-1"}, "value": [0, "3"]}]
        return []

    async def query_range(self, expr, start, end, step):
        return []

    async def healthy(self):
        return True

    async def aclose(self):
        pass


def run():
    with TestClient(app) as c:
        c.app.state.prom = FakeProm()
        ok = 0

        def check(name, cond):
            nonlocal ok
            assert cond, f"FAILED: {name}"
            ok += 1
            print("  ok:", name)

        check("health no-auth 200", c.get("/api/health").status_code == 200)
        check("summary needs key -> 401", c.get("/api/usage/summary").status_code == 401)
        check("bad key -> 401", c.get("/api/usage/summary", headers={"X-API-Key": "nope"}).status_code == 401)
        check("viewer cannot enroll -> 403", c.post("/api/users", headers=V, json={"account_uuid": "x"}).status_code == 403)

        s = c.get("/api/usage/summary", headers=V).json()
        check("summary tokens summed", s["total_tokens"] == 400)  # 100 * 4 types
        check("summary cost", s["estimated_cost_usd"] == 1.5)
        check("summary sessions int", s["sessions"] == 3)

        check("bad filter -> 400", c.get("/api/usage/summary?model=bad;drop", headers=V).status_code == 400)
        check("bad date -> 400", c.get("/api/usage/history?start=notadate", headers=V).status_code == 400)

        check("quota unknown on Team", c.get("/api/usage/quota", headers=V).json()["windows"]["five_hour"] is None)

        check("admin enroll -> 201", c.post("/api/users", headers=A, json={"account_uuid": "uuid-1", "label": "T", "team": "DigitalX"}).status_code == 201)
        users = c.get("/api/users", headers=V).json()["users"]
        check("enrolled user present", any(u["account_uuid"] == "uuid-1" and u["enrolled"] for u in users))
        check("admin unenroll", c.delete("/api/users/uuid-1", headers=A).status_code == 200)

        # Unknown (no series) must stay Unknown (null), never become zero.
        class EmptyProm(FakeProm):
            async def query(self, expr, time=None):
                return []

        c.app.state.prom = EmptyProm()
        s2 = c.get("/api/usage/summary", headers=V).json()
        check("no data -> total_tokens is null (Unknown)", s2["total_tokens"] is None)
        check("no data -> cost is null (Unknown)", s2["estimated_cost_usd"] is None)

        # ---- actual quota ingestion (reporter role) ----
        c.app.state.prom = FakeProm()
        R = {"X-API-Key": "repkey"}
        now = int(time.time())

        def obs(email="alice@example.com", observed=None, pct=42.0, reset=None):
            return {"schema": 1, "source": "claude_code_usage_report",
                    "observed_at": observed or now,
                    "subject": {"email": email, "org_id": "org-1", "org_name": "Org", "subscription_type": "team"},
                    "limits": [{"kind": "weekly_all", "percent": 10.0, "resets_at": now + 86400},
                               {"kind": "session", "percent": pct, "resets_at": reset or now + 3600,
                                "severity": "warning", "is_active": True}],
                    "extra_usage": {"is_enabled": False}}

        check("ingest no key -> 401", c.post("/api/quota/observations", json=obs()).status_code == 401)
        check("ingest viewer -> 403", c.post("/api/quota/observations", headers=V, json=obs()).status_code == 403)
        check("reporter cannot read -> 401", c.get("/api/quota", headers=R).status_code == 401)
        check("reporter bound mismatch -> 403", c.post("/api/quota/observations", headers=R, json=obs("bob@example.com")).status_code == 403)
        check("percent > 100 -> 422", c.post("/api/quota/observations", headers=R, json=obs(pct=150)).status_code == 422)
        check("old observation -> 400", c.post("/api/quota/observations", headers=R, json=obs(observed=now - 3 * 86400)).status_code == 400)
        bad = obs(); bad["source"] = "estimate"
        check("non-actual source -> 422", c.post("/api/quota/observations", headers=R, json=bad).status_code == 422)
        check("reporter ingest -> 201", c.post("/api/quota/observations", headers=R, json=obs()).status_code == 201)
        check("unbound reporter any email -> 201", c.post("/api/quota/observations", headers={"X-API-Key": "openkey"}, json=obs("bob@example.com", observed=now - 7200, reset=now - 60)).status_code == 201)

        c.post("/api/users", headers=A, json={"account_uuid": "uuid-1", "label": "Alice", "team": "DigitalX", "email": "alice@example.com"})
        qa = c.get("/api/quota", headers=V).json()
        check("quota basis is actual", qa["basis"] == "actual_subscription_quota")
        alice = next(a for a in qa["accounts"] if a["label"] == "Alice")
        check("email masked", alice["email_masked"] == "al***@example.com" and "alice@" not in str(qa))
        sess = next(l for l in alice["limits"] if l["kind"] == "session")
        check("session current with remaining", sess["state"] == "current" and sess["percent_remaining"] == 58.0)
        check("session ordered first", alice["limits"][0]["kind"] == "session")
        bob = next(a for a in qa["accounts"] if a["email_masked"].startswith("bo"))
        bsess = next(l for l in bob["limits"] if l["kind"] == "session")
        check("stale account flagged", bob["freshness"] == "stale")
        check("past reset withholds percent", bsess["state"] == "reset_since_observation" and bsess["percent_used"] is None)
        older = obs(observed=now - 600, pct=5.0)
        c.post("/api/quota/observations", headers=R, json=older)
        qa2 = c.get("/api/quota", headers=V).json()
        a2 = next(a for a in qa2["accounts"] if a["label"] == "Alice")
        check("out-of-order observation ignored", next(l for l in a2["limits"] if l["kind"] == "session")["percent_used"] == 42.0)

        # ---- rolling windows: observed consumption, not quota ----
        w = c.get("/api/usage/windows", headers=V).json()
        check("windows basis not quota", w["basis"] == "observed_consumption_not_quota")
        check("windows per-user 5h/7d", w["users"][0]["tokens_5h"] == 100 and "tokens_7d" in w["users"][0])
        c.app.state.prom = EmptyProm()
        w2 = c.get("/api/usage/windows", headers=V).json()
        check("windows no data -> Unknown", w2["org"]["tokens_5h"] is None and w2["users"] == [])

        print(f"\nAll {ok} checks passed.")


if __name__ == "__main__":
    run()
