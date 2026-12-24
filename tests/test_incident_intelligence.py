"""Phase 5F-P policy, traceability and isolation regressions."""

import unittest
import json
from backend.sourcing_demo.scripts import supplier_contacts as directory
from backend.sourcing_demo.scripts import (
    incident_risk as risk,
    incident_pipeline as pipeline,
)


class ProjectionTests(unittest.TestCase):
    def test_review_boundaries(self):
        self.assertEqual(risk.threshold_reasons(85_000_000, 85), [])
        self.assertEqual(risk.threshold_reasons(85_000_001, 85), ["EXPOSURE"])
        self.assertEqual(risk.threshold_reasons(85_000_000, 84), ["LOW_CONFIDENCE"])
        self.assertEqual(
            risk.threshold_reasons(85_000_001, 84), ["EXPOSURE", "LOW_CONFIDENCE"]
        )

    def test_baseline_shortfall(self):
        days = ["01", "02", "03"]
        rows = risk.project(0, {}, dict(zip(days, [10, 4, 5])), days, "02", "03", 8)
        self.assertEqual([x[-1] for x in rows], [0, 8, 0])

    def test_stock_protection(self):
        self.assertFalse(
            any(
                x[-1]
                for x in risk.project(
                    100, {}, dict(a=40, b=40), ["a", "b"], "a", "b", 40
                )
            )
        )


@unittest.skipUnless(
    (directory.OUT / directory.DB).exists(), "Generate supplier directory first"
)
class ContactTests(unittest.TestCase):
    def setUp(self):
        self.db = directory.connect(directory.OUT / directory.DB)
        self.addCleanup(self.db.close)

    def test_limits(self):
        for contact, action, expected in [
            ("SUP-0001-F1/SITE", "ETA", True),
            ("SUP-0001/ACCOUNT", "PRICE", True),
            ("SUP-0001/LOGISTICS", "SIGN", False),
            ("SUP-0001/DIRECTOR", "SIGN", True),
            ("SUP-0002/DIRECTOR", "SIGN", False),
            ("SUP-0001-F3/SITE", "ETA", False),
        ]:
            self.assertEqual(
                directory.permits(
                    self.db, contact, "SUP-0001", "SUP-0001-F1", action, "2024-01-16"
                ),
                expected,
            )

    def test_expiry_and_upstream(self):
        self.assertFalse(
            directory.permits(
                self.db, "SUP-0001/DIRECTOR", "SUP-0001", None, "SIGN", "2028-01-01"
            )
        )
        self.assertFalse(
            directory.permits(
                self.db, "UP-0001/DIRECTOR", "UP-0001", None, "SIGN", "2026-01-01"
            )
        )

    def test_no_cycles(self):
        parents = dict(self.db.execute("select id,manager from contacts"))
        for person in parents:
            seen = set()
            while person:
                self.assertNotIn(person, seen)
                seen.add(person)
                person = parents[person]


@unittest.skipUnless((pipeline.OUT / pipeline.DB).exists(), "Generate incidents first")
class CaseTests(unittest.TestCase):
    def setUp(self):
        self.db = pipeline.connect()
        self.addCleanup(self.db.close)

    def test_point_in_time(self):
        case = pipeline.evidence(self.db, "INC-HIST-000002")
        self.assertEqual(case["order"]["latest_promise"], "2024-01-30")
        self.assertEqual(case["order"]["legal_due"], "2024-01-27")
        self.assertTrue(case["attachments"])
        self.assertTrue(all(m["day"] <= "2024-01-16" for m in case["messages"]))
        self.assertNotIn("401840", json.dumps(case))
        self.assertNotIn("2024-02-01", json.dumps(case))

    def test_incomplete_cost(self):
        n = self.db.execute(
            "select count(*) from routing where estimate_status='PARTIAL' and review=1"
        ).fetchone()[0]
        self.assertGreater(n, 0)
        self.assertIsNone(
            self.db.execute(
                "select incident from routing where estimate_status='PARTIAL' and review=0"
            ).fetchone()
        )

    def test_backup_quote_requires_review(self):
        x = self.db.execute("select * from routing where po='HIST-000121'").fetchone()
        self.assertEqual(
            (x["action"], x["supplier"], x["review"]), ("BACKUP", "SUP-0053", 1)
        )
        self.assertEqual(x["incremental_option_paise"], x["premium"] + x["freight"])
        self.assertGreater(x["purchase"], x["incremental_option_paise"])

    def test_outcomes_separate(self):
        x = self.db.execute(
            "select * from outcomes where incident='INC-SIM-000256'"
        ).fetchone()
        self.assertEqual(x["resolution"], "UNOBSERVED")
        self.assertIsNone(x["actual_arrival"])
        self.assertIsNone(x["recovered"])

    def test_corruptions(self):
        for check, sql in [
            (
                "review gates",
                "update decisions set review=0 where incident='INC-HIST-000121'",
            ),
            (
                "draft safety",
                "update drafts set status='SENT' where incident='INC-HIST-000002'",
            ),
            (
                "shortage identity",
                "update daily set incremental=incremental+1 where incident='INC-HIST-000002'",
            ),
        ]:
            # Override one table with a temporary copy. Published data stays read-only.
            table = sql.split()[1]
            self.db.execute(f"create temp table {table} as select * from main.{table}")
            self.db.execute(sql)
            self.assertIsNotNone(
                self.db.execute(pipeline.validate_incidents.CHECKS[check]).fetchone(),
                check,
            )
            self.db.execute(f"drop table temp.{table}")
