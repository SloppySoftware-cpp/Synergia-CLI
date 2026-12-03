"""Offline API tests: auth, RBAC, validation, and Unknown-vs-zero handling.

Prometheus is mocked, so this runs without the telemetry stack:
    cd backend && .venv/bin/python test_api.py
"""
import os

os.environ.setdefault("SYNERGIA_API_KEYS", "adminkey:admin,viewerkey:viewer")
os.environ.setdefault("SYNERGIA_DATA_DIR", "/tmp/synergia-test-data")
os.environ.setdefault("SYNERGIA_PROMETHEUS_URL", "http://127.0.0.1:9090")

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

        print(f"\nAll {ok} checks passed.")


if __name__ == "__main__":
    run()
