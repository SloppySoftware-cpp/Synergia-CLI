import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from serve import sanitize, create_server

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

if __name__=="__main__":
    unittest.main()
