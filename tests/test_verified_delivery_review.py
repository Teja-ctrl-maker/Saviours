import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from backend.app.main import app
from backend.sourcing_demo.linked_erp import DATA


class VerifiedDeliveryReviewTests(unittest.TestCase):
    def test_approvals_resumes_saved_case_with_verified_arrival(self):
        cases = json.loads((DATA / "sample_replies.json").read_text(encoding="utf-8"))
        with TemporaryDirectory() as directory:
            db = Path(directory) / "incident.sqlite"
            with (patch("backend.app.main.DATABASE_PATH", db),
                  patch("backend.app.db.DATABASE_PATH", db),
                  patch("backend.app.email_approvals.APPROVAL_API_KEY", "review-test"),
                  patch.dict("os.environ", {"SUPPLYGUARD_CHAT_HANDOFF_API_KEY": "handoff-test"})):
                headers = {"X-API-Key": "review-test"}
                handoff = {"X-Handoff-Key": "handoff-test"}
                saved = []
                with TestClient(app) as client:
                    for case in cases:
                        run_id = str(uuid4())
                        base = "/api/v1/approval-email"
                        started = client.post(f"{base}/chat/{run_id}/start", headers=handoff, json={
                            "po_id": case["po"], "as_of_ist": case["day"], "source_ref": "Original delay notice",
                            "excerpt": "Shipment delayed. We will share the receipt when available.",
                        })
                        self.assertEqual(started.status_code, 200, started.text)
                        paused = started.json()
                        self.assertEqual(paused["status"], "PAUSED_HITL_REQUIRED")
                        self.assertIsNone(paused["assessment"]["arrival"])
                        saved.append((case, f"{base}/{run_id}", paused))
                # Restart the website app and resume from the original SQLite checkpoint.
                with TestClient(app) as client:
                    for case, path, paused in saved:
                        old = client.get(path, headers=headers).json()["workflow"]
                        self.assertEqual(old["checkpoint_id"], paused["checkpoint_id"])
                        arrival = {"day": case["day"], "kind": "REPORTED_RECEIPT", "evidence_ref": "Signed POD-01"}
                        evidence = {"as_of_ist": case["day"], "arrival": arrival, "complete_quantity_confirmed": True,
                                    "outstanding_units": 0, "claim": {"state": "NO_CLAIM"}}
                        review = {"checkpoint_id": old["checkpoint_id"], "action": "REASSESS", "evidence": evidence}
                        invalid = {**review, "evidence": {**evidence, "as_of_ist": "2026-01-01"}}
                        self.assertEqual(client.post(path + "/review", json=invalid, headers=headers).status_code, 422)
                        result = client.post(path + "/review", json=review, headers=headers)
                        self.assertEqual(result.status_code, 200, result.text)
                        completed = result.json()
                        self.assertEqual(completed["run_id"], old["run_id"])
                        self.assertEqual(completed["status"], "COMPLETED")
                        self.assertEqual(completed["assessment"]["arrival"], arrival)
                        self.assertEqual(completed["assessment"]["contract_penalty"]["penalty_inr"], case["amount"])
                        self.assertEqual(completed["disruption"]["arrival_evidence_ref"], "Signed POD-01")
                        self.assertEqual(completed["source"]["ref"], "Original delay notice")
                        self.assertIn("reply_draft", completed["report"])
                        self.assertEqual(completed["stages"].count("analyze_mrp"), 2)
                        self.assertEqual(client.post(path + "/review", json=review, headers=headers).status_code, 409)
