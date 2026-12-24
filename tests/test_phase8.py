"""Read-only acceptance checks for the synthetic decision replay."""

import unittest
from datetime import datetime, timedelta
from backend.sourcing_demo.scripts import phase8 as replay


class Deadlines(unittest.TestCase):
    def test_cutoff_and_priority(self):
        start = datetime(2026, 1, 20, 9)
        self.assertEqual(replay.deadline(start, "CRITICAL"), start + timedelta(hours=1))
        self.assertEqual(
            replay.deadline(start, "LOW", None, "2026-01-20"),
            start + timedelta(hours=9),
        )
        self.assertLess(replay.deadline(start, "HIGH", "2026-01-19"), start)


@unittest.skipUnless((replay.OUT / replay.DB).exists(), "Build phase 8 first")
class Replay(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.db = replay.connect()
        cls.addClassCleanup(cls.db.close)

    def test_all_batches(self):
        for i in range(1, 5):
            with self.subTest(batch=i):
                replay.validate(self.db, i)

    def test_two_stage_case(self):
        rows = self.db.execute(
            "select as_of,action,spend,cost from recommendations where incident='INC-HIST-006423' order by revision"
        )
        self.assertEqual(
            list(map(tuple, rows)),
            [
                ("2024-05-21", "REQUEST_QUOTES", 0, None),
                ("2024-05-22", "BACKUP", 112733, 183219),
            ],
        )

    def test_pack_rounding(self):
        self.assertEqual(
            tuple(
                self.db.execute(
                    "select qty,excess_qty from executions where version='INC-HIST-009109/2'"
                ).fetchone()
            ),
            (150, 5),
        )

    def test_alternative_spend(self):
        row = self.db.execute(
            """select x.sid,y.sid,e.spend,b.cost from approvals a join executions e using(request) join options o on o.option_id=a.original join options b on b.option_id=a.selected join option_allocations x on x.plan=o.plan join option_allocations y on y.plan=b.plan where a.original!=a.selected"""
        ).fetchone()
        self.assertEqual(tuple(row), ("SUP-0355", "SUP-0255", 2418252, 2690856))

    def test_invalid_snapshot(self):
        self.db.execute("create temp table approvals as select * from main.approvals")
        try:
            self.db.execute(
                "update temp.approvals set snapshot='wrong' where version='INC-HIST-006423/2'"
            )
            with self.assertRaisesRegex(ValueError, "Stale approval"):
                replay.validate(self.db, 3)
        finally:
            self.db.execute("drop table temp.approvals")

    def test_no_duplicate_or_unauthorized_execution(self):
        self.assertIsNone(
            self.db.execute(
                "select version from executions group by version having count(*)>1"
            ).fetchone()
        )
        self.assertIsNone(
            self.db.execute(
                "select request from executions join approvals using(request) where approvals.status!='APPROVED'"
            ).fetchone()
        )

    def test_input_separation(self):
        for table in ["questions", "application_inputs"]:
            columns = {r[1] for r in self.db.execute(f"pragma table_info({table})")}
            self.assertFalse(
                columns.intersection(
                    {
                        "expected",
                        "selected",
                        "answerability",
                        "reviewer",
                        "actual_loss",
                        "outcome",
                        "decision",
                        "status",
                    }
                )
            )
        self.assertIsNone(
            self.db.execute(
                "select incident from versions join negotiations n on n.version=versions.id where n.issued>as_of or versions.revision=1"
            ).fetchone()
        )

    def test_future_evidence(self):
        self.db.execute(
            "create temp table evidence as select * from main.evidence limit 1"
        )
        try:
            self.db.execute("update temp.evidence set known='2030-01-01'")
            with self.assertRaises(ValueError):
                replay.validate(self.db, 1)
        finally:
            self.db.execute("drop table temp.evidence")

    def test_policy_boundaries_and_disqualified_backup(self):
        # Replay the production rule selection on isolated temporary rows.
        sql = (replay.p.ROOT / "database/schema/phase8_2.sql").read_text(
            encoding="utf-8-sig"
        )
        query = sql.split("CREATE TABLE policy_results AS")[1].split(";")[0]
        with replay.closing(replay.connect()) as db:
            db.execute(
                "create temp table options as select * from main.options where option_id='INC-HIST-006423-FAST-RETAIN'"
            )
            db.execute(
                "create temp table decision_cases as select * from main.decision_cases where incident='INC-HIST-006423'"
            )
            db.execute(
                "update temp.decision_cases set confidence=0.85,unmitigated=85000000"
            )
            self.assertFalse(
                {"EXPOSURE", "CONFIDENCE"} & {r["rule"] for r in db.execute(query)}
            )
            db.execute(
                "update temp.decision_cases set confidence=0.84,unmitigated=85000001"
            )
            db.execute(
                "update temp.options set qualified=0,quote_ok=0,capacity_ok=0,spend=999999999999"
            )
            results = {r["rule"]: r["effect"] for r in db.execute(query)}
            for rule in ["EXPOSURE", "CONFIDENCE"]:
                self.assertEqual(results[rule], "REVIEW")
            for rule in ["UNQUALIFIED", "QUOTE", "CAPACITY"]:
                self.assertEqual(results[rule], "BLOCK")
            self.assertEqual(results["BUDGET"], "HOLD")

    def test_authority_dispute(self):
        sql = (replay.p.ROOT / "database/schema/phase8_1.sql").read_text(
            encoding="utf-8-sig"
        )
        query = sql.split("CREATE TABLE conflicts AS")[1].split(";")[0]
        with replay.closing(replay.connect()) as db:
            db.execute(
                "create temp table decision_cases as select * from main.decision_cases where incident='INC-HIST-006423'"
            )
            db.execute("update temp.decision_cases set authorized=0")
            result = db.execute(query).fetchone()
            self.assertEqual(result["resolution"], "OPEN")
            self.assertIsNone(result["selected"])
