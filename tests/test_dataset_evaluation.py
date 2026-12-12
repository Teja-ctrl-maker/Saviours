from pathlib import Path
import runpy
import tempfile
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend.app.main import app


class DatasetEvaluationTests(unittest.TestCase):
    def test_invalid_input_is_rejected_before_publishing(self):
        runner = runpy.run_path("SupplyGuard_Alternate_Suppliers/evaluation/run_dataset_eval.py")
        a = {"scenario_id": "A"}
        b = {"scenario_id": "B"}
        c = {"scenario_id": "C"}
        for scenarios, targets, reason in (
            ([a, a], [a, b], "Duplicate scenario"),
            ([a, b], [a, a], "Duplicate expected plan"),
            ([a, b], [a, c], "IDs differ"),
        ):
            with self.subTest(reason=reason), tempfile.TemporaryDirectory() as directory:
                evaluate = runner["main"]
                with patch.dict(evaluate.__globals__, {
                    "ROOT": Path(directory), "read_jsonl": lambda path: {
                        "scenarios.jsonl": scenarios, "offers.jsonl": [], "expected_plans.jsonl": targets,
                    }[path.name],
                }):
                    with self.assertRaisesRegex(ValueError, reason):
                        evaluate()
                self.assertFalse((Path(directory) / "evaluation_results").exists())

    def test_actual_plan_details_and_filter(self):
        # Benchmark routes are read-only and need no application lifespan.


        client = TestClient(app)
        route = "/api/v1/evaluation/scenarios"
        filtered = client.get(route, params={"status": "NO_ON_TIME_PLAN", "limit": 5}).json()
        self.assertEqual(filtered["total"], 577)
        self.assertTrue(all(row["actual_status"] == "NO_ON_TIME_PLAN" for row in filtered["items"]))
        self.assertNotIn("actual_plan_json", filtered["items"][0])
        for po, allocations, capacity, gap in (
            ("PO-000004", 2, None, 0),
            ("PO-000022", 0, 847, 280),
        ):
            with self.subTest(po=po):
                response = client.get(f"{route}/{po}")
                self.assertEqual(response.status_code, 200, response.text)
                result = response.json()
                actual, expected = result["actual_plan"], result["expected_plan"]
                self.assertEqual(len(actual["allocations"]), allocations)
                self.assertEqual(actual["allocations"], expected["allocations"])
                self.assertEqual(actual["full_arrival_date"], expected["full_arrival_date"])
                self.assertEqual(actual["landed_cost_paise"], expected["landed_cost_paise"])
                self.assertEqual(actual["unfilled_units"], gap)
                if capacity is not None:
                    self.assertEqual(actual["maximum_on_time_units_up_to_two_suppliers"], capacity)
