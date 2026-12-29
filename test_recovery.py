from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from fastapi.testclient import TestClient

from app import create_app
from ledger import ROOT
from merchant import receiver


class Recovery(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.folder = Path(work.name)
        self.client = TestClient(create_app(self.folder))
        self.addCleanup(self.client.close)
        self.sample = json.loads((ROOT / "events.json").read_text())[0]

    def submit(self, number=1042, rev=2, loss=False):
        return self.client.post(f"/orders/ORD-{number}/retry",
                                json={"revision": rev, "simulate_loss": loss})

    def count(self):
        with closing(sqlite3.connect(self.folder / "merchant.db")) as db:
            return db.execute("SELECT count(*) FROM receipts").fetchone()[0]

    def test_duplicate_and_late_delivery(self):
        self.assertFalse(self.client.post("/events", json=self.sample).json()["inserted"])
        case = self.client.get("/orders").json()[0]
        self.assertEqual([e["kind"] for e in case["events"]], ["authorized", "captured"])
        self.assertEqual(case["status"], "Ready")

    def test_conflicting_event_rejected(self):
        result = self.client.post("/events", json={**self.sample, "amount": 1})
        self.assertEqual(result.status_code, 409)

    def test_hold_and_wait_cannot_be_bypassed(self):
        for case in self.client.get("/orders").json()[1:6]:
            r = self.submit(int(case["id"][4:]), case["revision"])
            self.assertEqual(r.status_code, 409)
        self.assertEqual(self.count(), 0)

    def test_lost_receipt_with_restart(self):
        first = self.submit(loss=True).json()
        self.assertEqual(first["reason"], "Receipt unknown")
        self.assertEqual(self.count(), 1)
        with TestClient(create_app(self.folder)) as fresh:
            second = fresh.post("/orders/ORD-1042/retry", json={"revision": first["revision"]}).json()
        self.assertEqual(second["status"], "Delivered")
        self.assertEqual([a["outcome"] for a in second["attempts"]], ["unconfirmed", "duplicate"])
        self.assertEqual(self.submit(rev=second["revision"]).status_code, 409)
        self.assertEqual(self.count(), 1)

    def test_stale_review(self):
        self.client.post("/events", json={**self.sample, "event_id":"late", "kind":"authorized"})
        self.assertEqual(self.submit().status_code, 409)
        self.assertEqual(self.count(), 0)

    def test_refund_after_confirmation(self):
        self.assertEqual(self.submit().json()["status"], "Delivered")
        self.client.post("/events", json={**self.sample, "event_id":"refund", "kind":"refunded"})
        self.assertEqual(self.client.get("/orders").json()[0]["status"], "Hold")

    def test_two_operators_click(self):
        with ThreadPoolExecutor(2) as pool:
            codes = list(pool.map(lambda _: self.submit().status_code, range(2)))
        self.assertEqual(sorted(codes), [200, 409])
        self.assertEqual(self.count(), 1)

    def test_receiver_conflict(self):
        with TestClient(receiver(self.folder / "merchant.db")) as shop:
            response = shop.post("/confirm", headers={"Idempotency-Key":"confirm/ORD-1042"},
                                 json=dict(order_id="ORD-1042", amount=100,
                                           currency="INR", capture_id="other"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.submit().json()["reason"], "Merchant conflict")

    def test_invalid_payload(self):
        for field, value in [("amount", 1.5), ("time", "2026-01-01T11:00:00"), ("extra", 3)]:
            self.assertEqual(self.client.post("/events", json={**self.sample,field:value}).status_code, 422)
