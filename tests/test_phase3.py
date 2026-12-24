"""Phase 3 model tests and read-only checks of the generated simulation."""

from datetime import date, timedelta
import csv
import json
import sqlite3
import unittest
from backend.sourcing_demo.scripts import phase3 as p
from backend.sourcing_demo.scripts.validate_phase3 import replay, EXPORTS


class InventoryMath(unittest.TestCase):
    def test_stockout_vs_protection(self):
        flows = [(d, -150 + (1200 if d == 10 else 0)) for d in range(1, 11)]
        self.assertEqual(p.projection(1000, 300, flows), (5, 7, 350, 10))
        self.assertEqual(p.projection(1350, 300, flows), (8, None, 0, None))
        self.assertEqual(p.projection(1650, 300, flows), (None, None, 0, None))

    def test_combined_safety_stock(self):
        result = p.policy([80, 120] * 35, [8, 12] * 5, 0.95, 50000)
        self.assertEqual(result[6], "COMBINED")
        self.assertEqual(result[-3:-1], (346, 1346))

    def test_batch_cadence_and_fallback(self):
        self.assertEqual(p.policy(([0] * 6 + [70]) * 10, [10] * 6, 0.95, 1000)[0], "X")
        self.assertEqual(p.policy([5] * 60, [], 0.95, 1000)[6], "FALLBACK")
        self.assertEqual(p.policy([0] * 60, [10] * 6, 0.95, 1000)[-3:], (0, 0, 0))
        self.assertEqual(
            p.policy([0] * 60 + [200] + [0] * 9, [10] * 6, 0.95, 1000)[6], "EMPIRICAL"
        )
        self.assertEqual(p.policy([8, 12] * 35, [10] * 6, 0.95, 1000)[6], "DEMAND")

    def test_material_lot_fefo(self):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        model = p.Model(db, None)
        key = "PLANT-01", "M"
        posted = []
        model.move = lambda *args: posted.append(args)
        model.put(p.START, key, "a", 10, 200, p.START + timedelta(days=8), "x", "x")
        model.put(p.START, key, "b", 10, 100, p.START + timedelta(days=6), "x", "x")
        model.take(p.START, key, 13, "j")
        self.assertEqual(model.stock[key], 7)
        self.assertEqual(model.avg[key], 150)
        self.assertEqual([x[2] for x in posted if x[5] == "ISSUE"], ["b", "a"])
        with self.assertRaises(ValueError):
            model.take(p.START, key, 8, "j")

    def test_independent_replay_detects_corruption(self):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.executescript("""CREATE TABLE ledger(day,lot,mat,source,dest,qty,tx);
  CREATE TABLE balances(day,plant,mat,released,hold);
  INSERT INTO ledger VALUES('2024-01-01','L','M','SUPPLIER','PLANT-01-HOLD',3,1);
  INSERT INTO balances VALUES('2024-01-01','PLANT-01','M',0,3);""")
        replay(db)
        db.execute("UPDATE balances SET released=1")
        with self.assertRaisesRegex(ValueError, "Ledger mismatch"):
            replay(db)


PATH = p.OUT / "synthetic_phase3.sqlite"


@unittest.skipUnless(PATH.exists(), "Run the offline Phase 3 builder first")
class Snapshot(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.db = sqlite3.connect(PATH.as_uri() + "?mode=ro", uri=True)
        cls.addClassCleanup(cls.db.close)
        cls.report = json.loads((p.OUT / "validation.json").read_text())

    def test_manifest(self):
        self.assertEqual(self.report["status"], "PASS")
        self.assertEqual(p.digest(PATH), self.report["database_sha256"])
        self.assertEqual(p.digest(p.SOURCE), self.report["history"][2])
        for key in EXPORTS:
            path = p.OUT / (key + ".csv")
            self.assertEqual(p.digest(path), self.report["sha256"][key])
            with path.open(encoding="utf-8-sig") as f:
                reader = csv.DictReader(f)
                self.assertEqual({r["source_label"] for r in reader}, {"SYNTHETIC"})

    def test_no_future_releases(self):
        self.assertFalse(
            self.db.execute("""SELECT tx FROM ledger WHERE day>'2027-06-30'
   OR (kind='RELEASE' AND lot IN (SELECT lot FROM lots WHERE release>'2027-06-30')) LIMIT 1""").fetchone()
        )
        self.assertEqual(
            self.db.execute("select count(*) from balances").fetchone()[0], 770 * 1277
        )

    def test_source_units(self):
        self.assertEqual(
            dict(self.db.execute("SELECT unit,count(*) FROM materials GROUP BY unit")),
            {"m": 25, "pcs": 150, "kg": 25},
        )
        self.assertEqual(
            self.db.execute("SELECT count(*) FROM outstanding_phase2").fetchone()[0],
            190,
        )
        self.assertEqual(
            self.db.execute(
                "SELECT count(*) FROM lots WHERE po LIKE 'HIST-%'"
            ).fetchone()[0],
            68374,
        )

    def test_cutoff_and_policy(self):
        self.assertFalse(
            self.db.execute(
                "SELECT po FROM replenishment WHERE decision<'2027-01-01'"
            ).fetchone()
        )
        day = date(2026, 10, 1)
        plant, mat = "PLANT-01", "MAT-0001"
        demand = [
            r[0]
            for r in self.db.execute(
                """SELECT required FROM balances WHERE plant=? AND mat=? AND day<?
  ORDER BY day DESC LIMIT 90""",
                (plant, mat, day.isoformat()),
            )
        ]
        self.assertAlmostEqual(
            sum(demand) / 90,
            self.db.execute(
                "SELECT mean FROM planning WHERE day=? AND plant=? AND mat=?",
                (day.isoformat(), plant, mat),
            ).fetchone()[0],
        )

    def test_aging_and_transfers(self):
        self.assertIsNotNone(
            self.db.execute("SELECT id FROM transfers LIMIT 1").fetchone()
        )
        self.assertFalse(
            self.db.execute(
                "SELECT id FROM transfers WHERE prior_stock-qty<donor_floor OR dest=plant"
            ).fetchone()
        )
        self.assertFalse(
            self.db.execute(
                "SELECT lot FROM lot_balance WHERE usable_remaining<0 LIMIT 1"
            ).fetchone()
        )

    def test_independent_scenarios(self):
        self.assertEqual(
            self.db.execute("SELECT count(*) FROM benchmark_stress").fetchone()[0], 1500
        )
        self.assertFalse(
            self.db.execute("""SELECT po FROM benchmark_stress WHERE delayed_gap-baseline_gap!=incremental_gap
   OR (deadline=revised_arrival AND incremental_gap!=0)""").fetchone()
        )

    def test_stoppage_and_margin_are_distinct(self):
        self.assertIsNotNone(
            self.db.execute(
                "SELECT job FROM order_risk WHERE initial_margin_at_risk>0 AND unresolved_margin_paise=0 LIMIT 1"
            ).fetchone()
        )
        self.assertFalse(
            self.db.execute(
                "SELECT day FROM production_losses WHERE idle_minutes<0 OR idle_minutes+busy>870"
            ).fetchone()
        )

    def test_decision_dates_and_quantities(self):
        cases = {r["po_id"]: r for r in p.read_rows("scenarios")}
        for po, day, qty, plant, mat, unit, opening in self.db.execute(
            "SELECT po,decision,remaining,plant,mat,unit,opening FROM benchmark_stress"
        ):
            case = cases[po]
            self.assertEqual(
                (day, qty, plant, mat, unit),
                (
                    case["as_of_ist"],
                    case["units_to_source"],
                    case["plant_id"],
                    case["material_id"],
                    case["unit"],
                ),
            )
            row = self.db.execute(
                "SELECT released-backlog FROM balances WHERE day=? AND plant=? AND mat=?",
                (day, plant, mat),
            ).fetchone()
            self.assertEqual(opening, row[0])

    def test_capacity_belongs_to_chosen_supplier(self):
        with sqlite3.connect(p.SOURCE.as_uri() + "?mode=ro", uri=True) as original:
            limits = dict(
                original.execute("SELECT resource,daily_minutes*7/2 FROM resources")
            )
        original.close()
        for (
            resource,
            day,
            upper,
            minutes,
        ) in self.db.execute("""SELECT resource,decision,weekly_limit,sum(minutes)
           FROM replenishment JOIN suppliers USING(cap) GROUP BY 1,2,3"""):
            self.assertEqual(upper, limits[resource], (resource, day))
            self.assertLessEqual(minutes, upper)

    def test_bill_of_materials(self):
        self.assertEqual(
            self.db.execute("SELECT count(*) FROM products").fetchone()[0], 109
        )
        self.assertIsNone(
            self.db.execute("""SELECT sku FROM bom_explosion b LEFT JOIN materials m USING(mat)
          WHERE b.unit!=m.unit OR m.name IS NULL OR per_product<=0 LIMIT 1""").fetchone()
        )
        self.assertIsNone(
            self.db.execute("""SELECT a.parent FROM bom a JOIN bom b ON a.component=b.parent
          JOIN bom c ON b.component=c.parent LIMIT 1""").fetchone()
        )

    def test_balanced_lot_lineage(self):
        row = self.db.execute(
            """SELECT count(*),count(DISTINCT po) FROM supply_chain_impact"""
        ).fetchone()
        self.assertGreater(row[0], 0)
        self.assertGreater(row[1], 0)
        self.assertIsNone(
            self.db.execute("""SELECT lot FROM supply_chain_impact JOIN lots USING(lot)
          WHERE day<release OR day>=expiry LIMIT 1""").fetchone()
        )

    def test_demand_patterns(self):
        self.assertEqual(
            {
                r[0]
                for r in self.db.execute("SELECT distinct pattern FROM demand_profiles")
            },
            {"REPEAT", "SERVICE", "SEASONAL"},
        )
        self.assertTrue(
            self.db.execute(
                "SELECT 1 FROM demand_accuracy WHERE zero_weeks>0 AND pattern='SERVICE'"
            ).fetchone()
        )
        self.assertEqual(
            {r[0] for r in self.db.execute("SELECT distinct xyz FROM planning")},
            {"NONE", "X", "Y", "Z"},
        )
        self.assertIsNone(
            self.db.execute(
                "SELECT 1 FROM forecast WHERE firm+remaining<>max(firm,forecast_qty)"
            ).fetchone()
        )

    def test_forward_and_historical_separation(self):
        self.assertIsNone(
            self.db.execute("""SELECT 1 FROM purchases WHERE
            (source='FORWARD' AND ordered<'2027-01-01') OR
            (source='PHASE2' AND ordered>='2027-01-01') OR po LIKE 'PO-%'""").fetchone()
        )
        self.assertIsNone(
            self.db.execute("""SELECT 1 FROM transfers WHERE
            dispatch<'2027-01-01' OR arrival>'2027-06-30'""").fetchone()
        )

    def test_safety_formula_candidates(self):
        for service, expected in [(0.95, 346), (0.99, 488)]:
            demand = [80, 120] * 45
            self.assertEqual(
                p.policy(demand, [8, 12] * 8, service, 50000)[-3], expected
            )
        self.assertFalse(
            self.db.execute("""SELECT 1 FROM planning WHERE
            safety<0 OR rop<safety OR eoq<0 OR
            (method='EMPIRICAL' AND safety<>empirical_ss) OR
            (method='COMBINED' AND safety<>combined_ss) OR
            (method='FALLBACK' AND safety<>fixed_ss)""").fetchone()
        )

    def test_job_exceptions_keep_open_units(self):
        self.assertFalse(
            self.db.execute("""SELECT job FROM production_status s JOIN exceptions e ON s.job=e.reference
           WHERE kind='UNRESOLVED JOB' AND (s.remaining<>e.qty OR s.remaining<=0)""").fetchone()
        )
        self.assertIsNone(
            self.db.execute("""SELECT job FROM deliveries GROUP BY job HAVING
           sum(qty)>(SELECT qty FROM jobs j WHERE j.job=deliveries.job)""").fetchone()
        )

    def test_substitution_review_only(self):
        self.assertFalse(
            self.db.execute("""SELECT shortage FROM options WHERE action='SUBSTITUTE'
           AND status NOT IN ('TEST REQUIRED','INSUFFICIENT')""").fetchone()
        )
        self.assertFalse(
            self.db.execute("""SELECT job FROM consumption c LEFT JOIN requirements r USING(job,mat)
           WHERE r.job IS NULL LIMIT 1""").fetchone()
        )
