from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend.app.main import app


class RecoveryReplyTests(unittest.TestCase):
    def test_capacity_cutoff_and_review(self):
        key = {"X-API-Key": "test-review"}
        with TemporaryDirectory() as directory:
            path = Path(directory) / "incidents.sqlite"
            with (patch("backend.app.db.DATABASE_PATH", path), patch("backend.app.main.DATABASE_PATH", path),
                  patch("backend.app.email_approvals.APPROVAL_API_KEY", "test-review"), TestClient(app) as client):
                base = "/what-if-demo/api/v1/incidents/"
                saved = client.post(base + "ingest").json()
                base += saved["incident_id"]
                fixture = client.get("/what-if-demo/demo/fixture").json()
                for approved, expected in ((["B", "C"], 0), ([], 100), (["A", "B"], 30)):
                    comparison = {"scenarios": [{"name": "Late trusted backup",
                                                 "suppliers": [{"vendor_id": "A", "extra_days": 1}]}],
                                  "sourcing_policy": {**fixture["sourcing_policy"], "approved_vendor_ids": approved}}
                    result = client.post(base + "/what-if", json=comparison).json()
                    coverage = result["robust_recommendation"]["scenario_coverage"][0]
                    self.assertEqual(coverage["minimum_original_supplier_units"], expected)
                    request = {"result_hash": result["result_hash"], "comparison": comparison,
                               "confirmation_cutoff": fixture["deadline"] + "T13:00:00+05:30"}
                    queue = base + "/recovery-reply"
                    self.assertEqual(client.post(queue, json=request).status_code, 401)
                    bad = {**request, "result_hash": "0" * 64}
                    self.assertEqual(client.post(queue, headers=key, json=bad).status_code, 409)
                    staged = client.post(queue, headers=key, json=request)
                    self.assertEqual(staged.status_code, 200, staged.text)
                    self.assertEqual(client.post(queue, headers=key, json=request).json(), staged.json())
                    review = "/api/v1/approval-email/" + staged.json()["run_id"]
                    delivery = client.get(review, headers=key).json()["delivery"]
                    self.assertIn(f"{expected} ", delivery["plan"]["body"])
                    self.assertIn("13:00:00 IST", delivery["plan"]["body"])
                    self.assertIn(fixture["deadline"], delivery["plan"]["body"])
                    self.assertIn("\n\n", delivery["plan"]["body"])
                    if expected == 0:
                        initial_digest = delivery["plan_hash"]
                self.assertEqual(len(client.get("/api/v1/approval-email/queue", headers=key).json()["replies"]), 3)
                self.assertEqual(client.post(review + "/approve-sample", headers=key,
                                             json={"plan_hash": initial_digest}).status_code, 409)
                for invalid in ("2001-01-01T10:00:00Z", "2099-01-01T10:00:00Z", fixture["deadline"] + "T12:00"):
                    self.assertEqual(client.post(queue, headers=key, json={**request, "confirmation_cutoff": invalid}).status_code, 422)
                approval = {"plan_hash": delivery["plan_hash"]}
                self.assertEqual(client.post(review + "/send", headers=key, json=approval).status_code, 409)
                self.assertEqual(client.post(review + "/approve-sample", headers=key, json=approval).json()["status"],
                                 "SAMPLE_APPROVED")
