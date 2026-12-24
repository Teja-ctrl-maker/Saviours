"""Read-only Phase 9 acceptance tests, using the published synthetic corpus."""

from contextlib import closing
import unittest
from backend.sourcing_demo.scripts import phase9 as p


class SemanticTest(unittest.TestCase):
    def test_mask(self):
        self.assertEqual(
            p.semantic("PO-007 quantity 500"), p.semantic("PO-201 quantity 600")
        )
        self.assertNotEqual(p.semantic("delivery delay"), p.semantic("payment terms"))


@unittest.skipUnless((p.OUT / p.DB).exists(), "Build Phase 9 first")
class KnowledgeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.db = p.connect()
        cls.addClassCleanup(cls.db.close)

    def test_links(self):
        p.check(self.db, 1)
        row = self.db.execute(
            "select object from relationships where subject='po:HIST-006423' and relation='FROM_SUPPLIER'"
        ).fetchone()
        self.assertEqual(row[0], "supplier:SUP-0038")

    def test_dates(self):
        rows = self.db.execute(
            "select as_of from contexts where po='HIST-006423' order by revision"
        )
        self.assertEqual([r[0] for r in rows], ["2024-05-21", "2024-05-22"])

    def test_contract_text(self):
        p.check(self.db, 2)
        row = self.db.execute(
            "select * from chunks where doc='SG-SUP-0038-R1' and section='2.2'"
        ).fetchone()
        self.assertEqual(row["sha256"], p.digest(row["title"] + " " + row["body"]))

    def test_scoped_retrieval(self):
        try:
            import onnxruntime
            import faiss
        except ImportError:
            self.skipTest("Needs Phase 9 retrieval runtime")
        self.assertTrue(onnxruntime and faiss)
        search = p.Retriever(self.db)
        with self.assertRaises(PermissionError):
            search.search("INC-HIST-006423/1", "financial exposure", "supplier")
        with self.assertRaises(KeyError):
            search.search("MISSING", "unknown case")
        hits = search.search("INC-HIST-006423/1", "Section 2.2 delay damages", limit=40)
        self.assertEqual(hits[0]["section"], "2.2")
        self.assertTrue(
            all(
                h["known"] <= "2024-05-21"
                and h["access"] == "INTERNAL"
                and h["kind"] != "QUOTE"
                for h in hits
            )
        )
        later = search.search(
            "INC-HIST-006423/2", "supplier quotation freight", "finance", 20
        )
        self.assertTrue(any(h["kind"] == "QUOTE" for h in later))
        self.assertFalse(any(h["access"] == "AUDIT" for h in later))
        self.assertFalse(
            any(
                h["kind"] == "QUOTE"
                for h in search.search(
                    "INC-HIST-006423/2", "supplier quotation freight", "operations", 20
                )
            )
        )

    def test_daily_disruption(self):
        self.assertEqual(
            self.db.execute(
                "select incremental from calculations where version='INC-HIST-000056/1'"
            ).fetchone()[0],
            336,
        )
        self.assertEqual(
            dict(
                self.db.execute(
                    "select kind,hypothetical from what_if where version='INC-HIST-006423/1'"
                )
            ),
            {"DEMAND_PLUS_10_PERCENT": 65, "EXTRA_10_UNITS": 34},
        )

    def test_splits(self):
        p.check(self.db, 3)
        p.check(self.db, 4)
        columns = {r[1] for r in self.db.execute("pragma table_info(benchmark_inputs)")}
        self.assertFalse(
            columns
            & {
                "expected",
                "formula",
                "answerability",
                "behavior",
                "action",
                "prohibition",
            }
        )
        self.assertEqual(
            self.db.execute("select count(*) from benchmark_inputs").fetchone()[0], 1000
        )

    def test_cost(self):
        self.assertEqual(
            tuple(
                self.db.execute(
                    "select spend,cost,benefit from calculations where version='INC-HIST-006423/2'"
                ).fetchone()
            ),
            (112733, 183219, 996781),
        )

    def test_transitive_event_boundary(self):
        self.assertFalse(
            self.db.execute(
                """select incident from partitions join holdouts using(version) group by incident having count(distinct event_fold)>1"""
            ).fetchone()
        )

    def test_source_changes_fail(self):
        with closing(p.connect()) as d:
            d.execute("create temp table what_if as select * from main.what_if")
            d.execute(
                "update temp.what_if set original=-1 where version='INC-HIST-006423/1'"
            )
            with self.assertRaises(ValueError):
                p.check(d, 3)
