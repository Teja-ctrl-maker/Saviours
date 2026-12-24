"""Policy boundaries and snapshot regressions for the isolated Phase 4 layer."""

import json
import sqlite3
import unittest
from decimal import Decimal

from backend.sourcing_demo.scripts import phase4 as p, contract_rules as r
from backend.sourcing_demo.scripts.validate_phase4 import CHECKS


class Rules(unittest.TestCase):
    def test_all_methods(self):
        amounts = [r.charge(m, 100, 8, 3, 10000, 150) for m in r.METHODS + r.EXTRAS]
        self.assertEqual(
            amounts, [800, 800, 200, 2000, 300, 100, 300, 100, 150, 150, 150, 300]
        )
        self.assertEqual(r.money(Decimal("1.5")), 2)
        for m in ("freight", "procurement", "warranty"):
            self.assertIsNone(r.charge(m, 0, value=100))
            self.assertEqual(r.charge(m, 0, value=100, documented=125), 100)
        with self.assertRaises(ValueError):
            r.charge("freight", 0, documented=-1)
        with self.assertRaises(ValueError):
            r.charge("unknown", 0)

    def test_split_grace_and_cap(self):
        v = dict(grace=1, method="percentage_daily", rate=100, cap_bp=500)
        parts = [("2026-01-01", 90), ("2026-01-11", 10)]
        self.assertEqual(
            r.damages(v, 100, 100, "2026-01-01", parts, 2, True), (7, 70, 500, 70)
        )
        self.assertEqual(
            r.damages(v, 100, 100, "2026-01-01", parts, 2, False), (7, 700, 500, 500)
        )
        v["method"] = "fixed_daily"
        self.assertEqual(r.damages(v, 100, 100, "2026-01-01", parts, 9, True)[-1], 0)

    def test_version_knowledge_and_conflict(self):
        due = "2026-01-01"
        a = dict(
            status="APPROVED",
            known="2025-12-31",
            effective="2025-12-29",
            approver="AB",
            kind="EXTENSION",
            old_value=due,
            new_value="2026-01-05",
        )
        self.assertEqual(r.resolve(due, a, "2025-12-30", due), (due, False))
        self.assertEqual(r.resolve(due, a, due, due), (a["new_value"], False))
        a["status"] = "REJECTED"
        self.assertEqual(r.resolve(due, a, due, due), (due, False))
        a.update(status="APPROVED", approver=None)
        with self.assertRaises(ValueError):
            r.resolve(due, a, due, due)

    def test_force_majeure(self):
        onset = "2026-01-01"
        self.assertEqual(r.overlap(onset, 3, "2026-01-04", "2026-01-09"), 0)
        self.assertEqual(r.overlap(onset, 4, "2026-01-04", "2026-01-09"), 1)
        for issuer, delay, days, result in [
            ("UTILITY", 2, 1, ("PARTIAL", 1)),
            ("UTILITY", 2, 6, ("APPROVED", 3)),
            ("UTILITY", 3, 1, ("DENIED", 0)),
            ("UTILITY", 1, 0, ("DENIED", 0)),
            (None, 1, 1, ("MISSING", None)),
        ]:
            self.assertEqual(
                r.decide(
                    "GRID_OUTAGE", issuer, onset, r.day(onset, delay), 2, days, 3, 1
                ),
                result,
            )

    def test_permission(self):
        self.assertEqual(r.gate("PARTIAL", "SALE", 0)[0], "PROHIBITED")
        self.assertEqual(r.gate("SUBSTITUTE", "SALE", 1)[1], "Customer")


@unittest.skipUnless((p.OUT / p.DB).exists(), "Build the offline Phase 4 dataset first")
class Snapshot(unittest.TestCase):
    def setUp(self):
        self.db = p.connect(p.OUT, True)
        self.addCleanup(self.db.close)

    def test_immutable_sources(self):
        report = json.loads((p.OUT / "validation.json").read_text())
        self.assertEqual(
            report["inputs"], dict(zip([x.name for x in p.INPUTS], p.hashes()))
        )
        self.assertEqual(report["database_sha256"], p.digest(p.OUT / p.DB))
        self.assertEqual(report["status"], "PASS")

    def test_price_required(self):
        self.assertGreater(
            self.db.execute(
                "select count(*) from benchmark where forecast_paise is null and state='PRICE_REQUIRED'"
            ).fetchone()[0],
            0,
        )
        self.assertIsNone(
            self.db.execute(
                "select po from benchmark where (state='PRICE_REQUIRED')!=(forecast_paise is null)"
            ).fetchone()
        )

    def test_negative_controls(self):
        # All perturbations are confined to an in-memory copy.
        tmp = sqlite3.connect(":memory:")
        self.addCleanup(tmp.close)
        self.db.backup(tmp)
        for sql, name in [
            (
                "update results set deadline='2030-01-01' where ref='HIST-000001'",
                "deadline resolution",
            ),
            (
                "insert into ledger values('FAKE','2025-01-01','P','RECOVERED',10,null)",
                "unsupported recovery",
            ),
            ("update amendments set known='2030-01-01'", "valid changes"),
            ("update evidence_review set award=1", "evidence exclusions"),
        ]:
            tmp.execute(sql)
            self.assertIsNotNone(tmp.execute(CHECKS[name]).fetchone(), name)
            tmp.rollback()
        with self.assertRaises(sqlite3.IntegrityError):
            tmp.execute("delete from events")

    def test_worked_order(self):
        a = self.db.execute(
            "select doc,late,assessed from main.orders join results using(ref) where ref='SO-FG-1-012024-10-14'"
        ).fetchone()
        self.assertEqual(tuple(a), ("SG-C-100-R1", 10, 600000))

    def test_order_citations_as_of(self):
        ref, due, new, known = self.db.execute(
            "select ref,old_value,new_value,known from amendments where status='APPROVED' and kind='EXTENSION' limit 1"
        ).fetchone()
        old = r.order_terms(self.db, ref, r.day(known, -1))
        current = r.order_terms(self.db, ref, known)
        self.assertEqual((old["deadline"], current["deadline"]), (due, new))
        self.assertEqual(len(old["clauses"]), 7)
        self.assertEqual(len(current["clauses"]), 8)
        self.assertEqual(current["clauses"][-1]["title"], ref)
        with self.assertRaises(LookupError):
            r.order_terms(self.db, ref, "2020-01-01")

    def test_document_rates_and_caps(self):
        rows = self.db.execute(
            """select v.rate,v.grace,v.cap_bp,v.annual_cap,c.body from versions v join clauses c using(doc) where section='2.2'"""
        )
        for rate, grace, cap, annual, body in rows:
            for phrase in (
                f"charge {rate} ",
                f"{grace} calendar days",
                f"{cap} bp",
                f"{annual} paise",
            ):
                self.assertIn(phrase, body)

    def test_reconciliation(self):
        actual = self.db.execute(
            "select sum(gross),sum(recovered),sum(net) from main.exposure"
        ).fetchone()
        operating = self.db.execute(
            "select sum(modeled_cost_paise) from operational"
        ).fetchone()[0]
        liability = self.db.execute(
            "select sum(amount) from claims join versions using(doc) join agreements using(id) where side='SALE'"
        ).fetchone()[0]
        recovered = self.db.execute(
            "select sum(amount) from events where status='RECOVERED'"
        ).fetchone()[0]
        self.assertEqual(
            tuple(actual),
            (operating + liability, recovered, operating + liability - recovered),
        )
