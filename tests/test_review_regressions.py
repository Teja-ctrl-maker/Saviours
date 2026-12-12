from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import date
import sqlite3
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from fastapi.testclient import TestClient
import httpx

from backend.app.main import app
from backend.app.sample_replies import queue_recovery_reply
from backend.app.services import extract
from backend.sourcing_demo.backend.email_risk import EmailRiskRequest, assess_backup, assemble_email_risk


class ReviewRegressionTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.path = Path(directory) / "incidents.sqlite"
        self.enterContext(patch("backend.app.db.DATABASE_PATH", self.path))
        self.enterContext(patch("backend.app.main.DATABASE_PATH", self.path))
        self.enterContext(patch("backend.app.email_approvals.APPROVAL_API_KEY", "review-test"))
        self.client = self.enterContext(TestClient(app))

    def test_what_if_individual_plans_respect_policy(self):
        base = "/what-if-demo"
        incident = self.client.post(f"{base}/api/v1/incidents/ingest").json()["incident_id"]
        policy = self.client.get(f"{base}/demo/fixture").json()["sourcing_policy"]
        for approved in ([], ["E"]):
            with self.subTest(approved=approved):
                policy["approved_vendor_ids"] = approved
                result = self.client.post(f"{base}/api/v1/incidents/{incident}/what-if", json={
                    "sourcing_policy": policy, "scenarios": [{"name": "Policy check"}],
                })
                self.assertEqual(result.status_code, 200, result.text)
                comparison = result.json()
                for report in (comparison["baseline"], comparison["scenarios"][0]["report"]):
                    self.assertEqual(report["recommended_plan"]["allocations"], [])
                    self.assertEqual(report["recommended_plan"]["unfilled_units"], 100)
                    self.assertIsNone(report["financial_breakdown"]["backup_cost"])
        policy["approved_vendor_ids"] = ["B"]
        report = self.client.post(f"{base}/api/v1/incidents/{incident}/what-if", json={
            "sourcing_policy": policy, "scenarios": [{"name": "Only Supplier B"}],
        }).json()
        self.assertEqual(report["scenarios"][0]["report"]["recommended_plan"]["unfilled_units"], 30)

    def test_retry_is_atomic_and_changed_content_conflicts(self):
        url = "/api/v1/incidents/ingest"
        headers = {"Idempotency-Key": "retry-order"}
        original = {"notice_text": "SUP-B PRD-001 delayed 8 days", "source_type": "ERP"}

        def submit(_):
            return self.client.post(url, headers=headers, json=original)

        with ThreadPoolExecutor(max_workers=4) as executor:
            responses = list(executor.map(submit, range(4)))
        self.assertEqual([response.status_code for response in responses], [200] * 4)
        self.assertEqual(len({response.json()["incident_id"] for response in responses}), 1)
        changed = {**original, "notice_text": "SUP-B PRD-001 delayed 21 days"}
        self.assertEqual(self.client.post(url, headers=headers, json=changed).status_code, 409)
        with closing(sqlite3.connect(self.path)) as db:
            for table in ("incidents", "idem", "audit"):
                self.assertEqual(db.execute(f"SELECT count(*) FROM {table}").fetchone()[0], 1)

    def test_parser_ignores_transit_time_and_rejects_conflicting_delays(self):
        def delay(notice, explicit=None):
            return extract("SUP-B PRD-001 " + notice, "notice", "SUPPLIER", None,
                           delay=explicit)["delay_days"]

        self.assertEqual(delay("arrives in 3 days, which is 10 days late."), 10)
        self.assertEqual(delay("delayed by 7 days"), 7)
        self.assertEqual(delay("Delay: 8 days"), 8)
        self.assertIsNone(delay("arrives in 3 days"))
        self.assertIsNone(delay("7 days late; revised to 10 days late"))
        self.assertEqual(delay("7 days late; revised to 10 days late", 12), 12)

    def test_conditional_warehouse_coverage_keeps_penalty_pending(self):
        due = date(2032, 1, 22)
        request = EmailRiskRequest(po_id="PO-TEST", as_of_ist=date(2032, 1, 19),
                                   outstanding_units=20, arrival={"day": "2032-01-25",
                                   "kind": "ESTIMATED_ARRIVAL", "evidence_ref": "Supplier notice"})
        context = {"plant_linked_inventory": [{"available_qty": 20}],
                   "plant_confirmed_quote_options": [], "same_material_alternate_offer_count": 0}
        plan = assess_backup(context, request, due)
        self.assertEqual(plan["status"], "WAREHOUSE_COVERS")
        self.assertTrue(plan["conditional_on_outstanding_at_deadline"])
        self.assertEqual(plan["inventory_evidence"][0]["allocated_units"], 20)
        penalty = {"penalty_inr": None, "status": "PENDING_ARRIVAL_EVIDENCE"}
        order = {"po_id": "PO-TEST", "quantity": 50, "unit": "units", "material_name": "part",
                 "plant_id": "PLANT-1", "status": "OPEN", "delivery_deadline": due.isoformat()}
        report = assemble_email_risk(request, order, penalty, plan)
        self.assertIsNone(report["financial_risk"]["exposure_inr"])
        self.assertIn("INCOMPLETE_FINANCIAL_EVIDENCE", report["financial_risk"]["review_reasons"])
        missing = request.model_copy(update={"outstanding_units": None})
        self.assertEqual(assess_backup(context, missing, due)["status"], "PENDING_COMPLETE_DELIVERY_EVIDENCE")

    def test_saved_sample_still_listed_when_email_workflow_unavailable(self):
        sample = queue_recovery_reply({"subject": "Saved sample", "recovery": {"incident_id": str(uuid4())}})
        url = "/api/v1/approval-email/queue"
        headers = {"X-API-Key": "review-test"}
        with patch("backend.app.email_approvals.exchange",
                   new=AsyncMock(return_value=httpx.Response(503))):
            self.assertEqual(self.client.get(url).status_code, 401)
            response = self.client.get(url, headers=headers)
        self.assertEqual(response.status_code, 200)
        self.assertIn("temporarily unavailable", response.json()["warning"])
        self.assertEqual(response.json()["replies"][0]["run_id"], sample["run_id"])
