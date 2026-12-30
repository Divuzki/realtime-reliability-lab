import tempfile
import unittest
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

from fastapi.testclient import TestClient
from app import make_app


class LabTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = str(Path(self.tmp.name) / "test.sqlite3")
        self.client = self.enterContext(TestClient(make_app(self.path)))
        self.sid = self.client.post("/sessions").json()["session_id"]
        self.url = f"/sessions/{self.sid}"

    def event(self, seq=1, pos=500):
        return {"event_id": str(uuid4()), "sequence": seq, "position_ms": pos}

    def post(self, event):
        return self.client.post(self.url + "/events", json=event)

    def test_ready_and_trace(self):
        r = self.client.get("/ready")
        self.assertEqual(r.json(), {"status": "ready"})
        self.assertIn("X-Trace-ID", r.headers)

    def test_duplicate_and_reused_id(self):
        event = self.event()
        self.assertFalse(self.post(event).json()["duplicate"])
        self.assertTrue(self.post(event).json()["duplicate"])
        self.assertEqual(self.post({**event,"position_ms":600}).status_code, 409)
        self.assertEqual(self.client.get(self.url).json(), {"sequence":1,"position_ms":500})

    def test_out_of_order_and_regression(self):
        self.assertEqual(self.post(self.event(2)).status_code,409)
        self.assertEqual(self.post(self.event(1)).status_code,200)
        self.assertEqual(self.post(self.event(2,499)).status_code,409)
        self.assertEqual(self.post(self.event(2,600)).status_code,200)

    def test_restart_and_lost_ack(self):
        event = self.event()
        self.post(event)
        with TestClient(make_app(self.path)) as restart:
            self.assertEqual(restart.get(self.url).json(), {"sequence":1,"position_ms":500})
            self.assertTrue(restart.post(self.url+"/events", json=event).json()["duplicate"])
            self.assertEqual(restart.post(self.url+"/events",json=self.event(2,900)).status_code,200)

    def test_concurrent_duplicate(self):
        event = self.event()
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(self.post, [event,event]))
        self.assertEqual([r.status_code for r in results], [200,200])
        self.assertEqual(sorted(r.json()["duplicate"] for r in results), [False,True])

    def test_unknown_and_invalid(self):
        self.assertEqual(self.client.get(f"/sessions/{uuid4()}").status_code,404)
        self.assertEqual(self.post(self.event(0)).status_code,422)


if __name__ == "__main__":
    unittest.main()
