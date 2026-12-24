"""Independent checks on the generated offline dataset. Never touch the application DB."""

import hashlib
import json
import sqlite3
import unittest
from zoneinfo import ZoneInfo

from backend.sourcing_demo.scripts import facilities, geography, phase2, supplier_master


class GeographicTests(unittest.TestCase):
    def test_holes_and_multiple_parts(self):
        def square(a, b):
            return [(a, a), (b, a), (b, b), (a, b), (a, a)]

        shape = {
            "type": "MultiPolygon",
            "coordinates": [[square(0, 6), square(2, 4)], [square(8, 10)]],
        }
        self.assertTrue(geography.contains(shape, 1, 5))
        self.assertFalse(geography.contains(shape, 3, 3))
        self.assertTrue(geography.contains(shape, 9, 9))
        self.assertFalse(geography.contains(shape, 7, 7))

    def test_distance(self):
        self.assertAlmostEqual(facilities.distance((0, 0), (0, 1)), 111.195, places=2)
        self.assertEqual(facilities.distance((10, 10), (10, 10)), 0)


@unittest.skipUnless(
    (phase2.OUTPUT / "synthetic_phase2.sqlite").exists(), "Build offline Phase 2 first"
)
class Phase2Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.db = sqlite3.connect(":memory:")
        cls.addClassCleanup(cls.db.close)
        src = sqlite3.connect(
            (phase2.OUTPUT / "synthetic_phase2.sqlite").as_uri() + "?mode=ro", uri=True
        )
        src.backup(cls.db)
        src.close()
        cls.db.execute("PRAGMA foreign_keys=ON")

    def tearDown(self):
        self.db.rollback()

    def test_export_checksums(self):
        report = json.loads((phase2.OUTPUT / "validation.json").read_text())
        for name, expected in report["sha256"].items():
            self.assertEqual(
                hashlib.sha256((phase2.OUTPUT / name).read_bytes()).hexdigest(),
                expected,
            )

    def test_integrity(self):
        phase2.validate(self.db)

    def test_geography(self):
        rows = self.db.execute("""SELECT city,country,timezone FROM cities JOIN regions USING(region_id)
          JOIN countries USING(country_code)""").fetchall()
        self.assertEqual(len(rows), 37)
        self.assertIn(("Detroit", "United States", "America/Detroit"), rows)
        for _, _, zone in rows:
            ZoneInfo(zone)
        self.assertEqual(
            self.db.execute("""SELECT count(*) FROM headquarters JOIN suppliers USING(supplier_id)
          JOIN cities USING(city_id) JOIN regions USING(region_id) JOIN countries USING(country_code)
          WHERE city=headquarters_city AND country=headquarters_country AND region=headquarters_state""").fetchone()[
                0
            ],
            700,
        )
        self.assertEqual(
            dict(self.db.execute("SELECT plant_id,city_id FROM buyer_plants")),
            geography.PLANTS,
        )

    def test_source_identity(self):
        expected = {
            r["po_id"]: (
                r["incumbent_supplier_id"],
                r["material_id"],
                r["plant_id"],
                r["contract_id"],
            )
            for r in supplier_master.read_rows("scenarios")
        }
        self.assertEqual(
            expected,
            {
                r[0]: r[1:]
                for r in self.db.execute(
                    "SELECT po_id,supplier_id,material_id,plant_id,contract FROM benchmark_context"
                )
            },
        )
        expected = {
            (r["scenario_id"], r["quote_id"]): r["supplier_id"]
            for r in supplier_master.read_rows("offers")
        }
        self.assertEqual(
            expected,
            {
                (s, q): sid
                for s, q, sid in self.db.execute(
                    "SELECT scenario_id,quote_id,supplier_id FROM benchmark_quotes JOIN eligibility USING(capability)"
                )
            },
        )

    def test_corrupt_workforce(self):
        self.db.execute(
            "UPDATE facilities SET employees=employees+1 WHERE site='SUP-0001-F1'"
        )
        with self.assertRaisesRegex(ValueError, "headcount"):
            facilities.validate(self.db)

    def test_reject_overbooking(self):
        with self.assertRaises(sqlite3.IntegrityError):
            self.db.execute("UPDATE resource_month SET used_min=free_min+1")

    def test_bad_spend_and_future_evidence_detected(self):
        self.db.execute("UPDATE quotes SET landed_paise=0 WHERE order_id='HIST-000001'")
        self.assertIsNotNone(self.db.execute(phase2.CHECKS["pricing"]).fetchone())
        self.db.execute(
            "UPDATE orders SET signal_period='2026-12-31' WHERE order_id='HIST-000001'"
        )
        self.assertIsNotNone(
            self.db.execute(phase2.CHECKS["financial availability"]).fetchone()
        )

    def test_supplier_history_no_evidence(self):
        unknown = self.db.execute(
            "SELECT otif_pct FROM buyer_relationships WHERE historical_orders=0"
        ).fetchall()
        self.assertTrue(unknown)
        self.assertTrue(all(rate is None for (rate,) in unknown))

    def test_split_delivery_and_invoice(self):
        order, qty, total, complete = (
            self.db.execute("""SELECT order_id,r.qty,sum(s.qty),r.complete FROM
          order_results r JOIN shipments s USING(order_id) GROUP BY order_id HAVING count(*)>1 LIMIT 1""").fetchone()
        )
        self.assertEqual(qty, total)
        self.assertEqual(
            complete,
            self.db.execute(
                "SELECT issued FROM invoices WHERE order_id=?", (order,)
            ).fetchone()[0],
        )

    def test_no_premature_receipts(self):
        self.assertIsNone(
            self.db.execute("""SELECT order_id FROM order_results WHERE
          (due>'2026-12-31' AND otif IS NOT NULL) OR (complete IS NULL AND received=qty)""").fetchone()
        )

    def test_recurring_common_risks(self):
        for view in ("common_inputs", "shared_infrastructure", "common_ownership"):
            self.assertIsNotNone(
                self.db.execute(f"SELECT * FROM {view} LIMIT 1").fetchone()
            )
        self.assertEqual(
            self.db.execute(
                "SELECT sum(share_pct) FROM dependencies WHERE direct_id='SUP-0001'"
            ).fetchone()[0],
            100,
        )

    def test_no_future_evidence_per_purchase_order(self):
        self.assertEqual(
            self.db.execute(
                "SELECT count(*) FROM supplier_history_as_of_po"
            ).fetchone()[0],
            1500,
        )
        self.assertFalse(
            self.db.execute("""SELECT 1 FROM supplier_history_as_of_po
           WHERE due_lines=0 AND (otif_pct IS NOT NULL OR reject_pct IS NOT NULL)""").fetchone()
        )
        self.assertEqual(
            self.db.execute(
                "SELECT max(period_end) FROM available_financials"
            ).fetchone()[0],
            "2026-09-30",
        )
        order = self.db.execute(
            "SELECT order_id FROM orders WHERE signal_period IS NOT NULL LIMIT 1"
        ).fetchone()[0]
        self.db.execute(
            "UPDATE orders SET signal_period=NULL WHERE order_id=?", (order,)
        )
        self.assertIsNotNone(
            self.db.execute(phase2.CHECKS["published financial signals"]).fetchone()
        )

    def test_transfer_alternatives_require_evidence(self):
        row = self.db.execute("""SELECT capability,destination,target_certificate FROM transfer_review
            WHERE status LIKE 'QUALIFIED%' LIMIT 1""").fetchone()
        self.assertIsNotNone(row)
        self.db.execute(
            "UPDATE certificates SET valid_to='2026-09-01' WHERE certificate=?",
            (row[2],),
        )
        self.assertEqual(
            self.db.execute(
                """SELECT status FROM transfer_review WHERE capability=? AND
             destination=?""",
                row[:2],
            ).fetchone()[0],
            "INVALID CERTIFICATE",
        )

    def test_pack_and_message_regressions(self):
        self.db.execute("UPDATE benchmark_links SET ordered=1 WHERE po_id='PO-000017'")
        self.assertIsNotNone(
            self.db.execute(phase2.CHECKS["pack compatibility"]).fetchone()
        )
        self.db.execute(
            "UPDATE commitments SET recorded='2026-12-31' WHERE order_id='HIST-000001'"
        )
        self.assertIsNotNone(
            self.db.execute(phase2.CHECKS["commitment before dispatch"]).fetchone()
        )

    def test_communication_and_pricing(self):
        self.assertFalse(
            self.db.execute("""SELECT order_id FROM negotiations n JOIN quotes q USING(order_id)
          WHERE accepted_extra_bp>requested_extra_bp OR accepted_extra_bp+standing_bp!=negotiated_bp""").fetchone()
        )
        self.assertTrue(
            self.db.execute(
                "SELECT 1 FROM negotiations WHERE accepted_extra_bp>0 LIMIT 1"
            ).fetchone()
        )
        self.assertFalse(
            self.db.execute("""SELECT order_id FROM orders JOIN messages USING(order_id)
          WHERE instr(body,order_id)=0 OR source!='SYNTHETIC' LIMIT 1""").fetchone()
        )

    def test_separate_material_quality(self):
        totals = self.db.execute("""SELECT supplier_id,site,material_id,plant_id,unit,
            sum(s.qty),sum(s.rejected) FROM shipments s JOIN orders USING(order_id)
            JOIN eligibility USING(capability) JOIN materials USING(material_id)
            GROUP BY supplier_id,site,material_id,plant_id,unit ORDER BY 1,2,3,4,5""").fetchall()
        calculated = self.db.execute("""SELECT supplier_id,site,material_id,plant_id,unit,received,rejected
            FROM material_quality WHERE received IS NOT NULL ORDER BY 1,2,3,4,5""").fetchall()
        self.assertEqual(totals, calculated)
        self.assertEqual({row[4] for row in totals}, {"m", "kg", "pcs"})

    def test_all_exports_labeled(self):
        import csv

        for name in phase2.EXPORTS:
            with (phase2.OUTPUT / (name + ".csv")).open(encoding="utf-8-sig") as stream:
                rows = csv.DictReader(stream)
                self.assertIn("simulation_label", rows.fieldnames)
                self.assertEqual(
                    {r["simulation_label"] for r in rows}, {"SYNTHETIC BUSINESS DATA"}
                )
