import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path
import datetime as dt
import io
from serve import sanitize, create_server, Analytics, enterprise_report

class PilotTests(unittest.TestCase):
    def fixture(self):
        return {"source":"claude_code_statusline","observed_at":1234,
                "windows":{"five_hour":{"used_percentage":22,"resets_at":9999},
                           "seven_day":None},
                "private_token":"must not leave server"}

    def test_sanitize(self):
        r=sanitize(self.fixture())
        self.assertNotIn("private_token",r)
        self.assertEqual(r["windows"]["five_hour"]["used_percentage"],22)
        self.assertIsNone(r["windows"]["seven_day"])

    def test_invalid(self):
        for val in [True, -1, 101, float("nan")]:
            f=self.fixture()
            f["windows"]["five_hour"]["used_percentage"]=val
            with self.assertRaises(ValueError):
                sanitize(f)

    def test_live_nonloopback_refused(self):
        with self.assertRaises(ValueError):
            create_server("192.168.70.32",0,Path("unused.json"))

    def test_routes_and_sanitized_data(self):
        with tempfile.TemporaryDirectory() as tmp:
            file=Path(tmp)/"snapshot.json"
            file.write_text(json.dumps(self.fixture()),encoding="utf-8")
            srv=create_server("127.0.0.1",0,file)
            t=threading.Thread(target=srv.serve_forever,daemon=True)
            t.start()
            base=f"http://127.0.0.1:{srv.server_port}"
            try:
                with urllib.request.urlopen(base+"/health",timeout=3) as r:
                    self.assertEqual(json.load(r),{"status":"ok"})
                with urllib.request.urlopen(base+"/",timeout=3) as r:
                    self.assertIn(b"SYNERGIA CLI",r.read())
                with urllib.request.urlopen(base+"/api/snapshot",timeout=3) as r:
                    self.assertNotIn("private_token",json.load(r))
                with self.assertRaises(urllib.error.HTTPError) as error:
                    urllib.request.urlopen(base+"/snapshot.json",timeout=3)
                self.assertEqual(error.exception.code,404)
            finally:
                srv.shutdown()
                srv.server_close()
                t.join()

class AnalyticsTests(unittest.TestCase):
    def day(self):
        return (dt.datetime.now(dt.timezone.utc).date()-dt.timedelta(days=2)).isoformat()

    def test_analytics_nonloopback_refused(self):
        with self.assertRaises(ValueError):
            create_server("192.168.70.32",0,None,Analytics("console","k",fetch=lambda d,k:{}))

    def test_enterprise_parse_and_pagination(self):
        pages=[{"data":[{"user":{"email_address":"b@x"},"claude_code_metrics":{"core_metrics":{"distinct_session_count":5,"commit_count":2,"lines_of_code":{"added_count":40}}}}],"has_more":True,"next_page":"p2"},
               {"data":[{"user":{"email_address":"a@x"},"claude_code_metrics":None},{"user":{}}],"has_more":False}]
        seen=[]
        def opener(req,timeout):
            seen.append(req)
            return io.BytesIO(json.dumps(pages[len(seen)-1]).encode())
        r=enterprise_report("2026-12-01","secret",opener)
        self.assertEqual([x["actor"] for x in r["rows"]],["a@x","b@x"])
        self.assertEqual(r["rows"][1]["sessions"],5)
        self.assertIsNone(r["remaining_quota"])
        self.assertIn("page=p2",seen[1].full_url)
        self.assertEqual(seen[0].get_header("X-api-key"),"secret")

    def test_endpoints_cache_and_key_not_exposed(self):
        calls=[]
        def fetch(d,k):
            calls.append(d); return {"date_utc":d,"source":"fake","rows":[{"actor":"u@x","sessions":1}]}
        srv=create_server("127.0.0.1",0,None,Analytics("enterprise","sk-secret",fetch))
        t=threading.Thread(target=srv.serve_forever,daemon=True); t.start()
        base=f"http://127.0.0.1:{srv.server_port}"
        try:
            with urllib.request.urlopen(base+"/api/status",timeout=3) as r:
                self.assertEqual(json.load(r),{"live":True,"snapshot":False,"analytics":"enterprise"})
            for _ in range(2):
                with urllib.request.urlopen(base+"/api/analytics?date="+self.day(),timeout=3) as r:
                    body=r.read()
                    self.assertNotIn(b"sk-secret",body)
            self.assertEqual(len(calls),1)
            for bad in ["", "2020-01-01", "x"]:
                with self.assertRaises(urllib.error.HTTPError) as e:
                    urllib.request.urlopen(base+"/api/analytics?date="+bad,timeout=3)
                self.assertEqual(e.exception.code,400)
        finally:
            srv.shutdown(); srv.server_close(); t.join()

if __name__=="__main__":
    unittest.main()
