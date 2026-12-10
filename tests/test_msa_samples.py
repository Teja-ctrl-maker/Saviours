from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend.app.main import app
from backend.sourcing_demo.scripts.seed_msa_samples import seed


class MsaSampleTests(unittest.TestCase):
    def test_seed_and_approve_the_three_sample_replies(self):
        approval_key = "test-website-key"
        handoff_key = "test-handoff-key"
        with TemporaryDirectory() as directory:
            path = Path(directory) / "incidents.sqlite"
            with (patch("backend.app.db.DATABASE_PATH", path), patch("backend.app.main.DATABASE_PATH", path),
                  patch("backend.app.email_approvals.APPROVAL_API_KEY", approval_key),
                  patch.dict("os.environ", {"SUPPLYGUARD_CHAT_HANDOFF_API_KEY": handoff_key}),
                  TestClient(app) as client):
                reviewer = {"X-API-Key": approval_key}
                rows = seed(client, handoff_key)
                self.assertEqual(len(rows), 3)
                self.assertEqual(seed(client, handoff_key), rows)
                queue = "/api/v1/approval-email/queue"
                self.assertEqual(client.get(queue).status_code, 401)
                self.assertEqual(len(client.get(queue, headers=reviewer).json()["replies"]), 3)
                for row in rows:
                    path = "/api/v1/approval-email/" + row["incident_id"]
                    opened = client.get(path, headers=reviewer).json()
                    plan = opened["delivery"]["plan"]
                    self.assertIn(row["po_id"], plan["body"])
                    self.assertIn("backup_analysis", plan["llm_review"])
                    self.assertEqual(plan["calculation"]["financial_breakdown"]["backup_cost"], "0.00")
                    approval = {"plan_hash": opened["delivery"]["plan_hash"]}
                    self.assertEqual(client.post(path + "/send", json=approval, headers=reviewer).status_code, 409)
                    saved = client.post(path + "/approve-sample", json=approval, headers=reviewer).json()
                    self.assertEqual(saved["status"], "SAMPLE_APPROVED")
                    self.assertNotIn("sent_message_id", saved)
                self.assertEqual(client.get(queue, headers=reviewer).json()["replies"], [])
