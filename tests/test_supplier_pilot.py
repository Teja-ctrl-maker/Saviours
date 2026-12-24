import sqlite3
import unittest

from backend.sourcing_demo.scripts.supplier_pilot import build, SCHEMA


class SupplierPilotTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.db = sqlite3.connect(":memory:")
        build(cls.db)
        cls.addClassCleanup(cls.db.close)
        cls.db.execute("CREATE TEMP TABLE results AS SELECT * FROM comparisons")

    def test_integrity(self):
        self.assertEqual(self.db.execute("PRAGMA foreign_key_check").fetchall(), [])
        self.assertEqual(self.db.execute("""SELECT count(*) FROM scenarios s
            JOIN relationships r ON s.incumbent=r.id WHERE qualified_from IS NULL
            OR qualified_from>order_date OR qualified_until<deadline""").fetchone()[0], 0)
        self.assertFalse(self.db.execute("""SELECT line_id FROM history h LEFT JOIN receipts b USING(line_id)
            GROUP BY line_id HAVING sum(b.units) IS NULL OR sum(b.units)!=h.units
            OR min(b.arrived)<h.ordered_on""").fetchall())

    def test_coverage_and_unknowns(self):
        self.assertEqual(self.db.execute("""SELECT count(*),count(DISTINCT po_id)
            FROM results WHERE role='INCUMBENT'""").fetchone(), (1500, 1500))
        self.assertFalse(self.db.execute("""SELECT po_id,supplier_id FROM results
            GROUP BY po_id,supplier_id HAVING count(*)>1""").fetchall())
        self.assertGreater(self.db.execute("SELECT count(*) FROM results WHERE due_lines=0").fetchone()[0], 0)
        self.assertFalse(self.db.execute("""SELECT 1 FROM results WHERE due_lines=0 AND
            (otif_pct IS NOT NULL OR reject_pct IS NOT NULL)""").fetchall())

    def test_quote_constraints(self):
        self.assertGreater(self.db.execute("SELECT count(*) FROM results WHERE role='ALTERNATE'").fetchone()[0], 0)
        self.assertFalse(self.db.execute("""SELECT 1 FROM results x JOIN scenarios s USING(po_id)
            JOIN offers o ON o.scenario_id=s.scenario_id AND o.quote_id=x.quote_id
            WHERE o.relationship!=x.relationship OR o.observed>x.decision OR o.valid_until<x.decision
            OR o.hold_until<x.decision OR o.arrival>x.deadline OR o.confirmed<x.needed
            OR o.service!='CONFIRMED' OR x.qualified_from IS NULL OR x.qualified_until<x.decision
            OR x.landed_paise!=x.needed*o.unit_paise+o.freight_paise""").fetchall())

    def test_partial_and_future_receipts(self):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.executescript(SCHEMA)
        db.executescript("""
            INSERT INTO suppliers VALUES('S','Example');
            INSERT INTO materials VALUES('M','Part','pcs');
            INSERT INTO relationships VALUES(1,'S','M','P','2025-01-01','2027-01-01');
            INSERT INTO scenarios VALUES('A','PO',1,'C','1','2026-07-01','2026-07-05','2026-07-10',10,0,10);
            INSERT INTO history VALUES(1,1,'2026-06-01','2026-07-04',100);
            INSERT INTO receipts VALUES(1,1,'2026-07-03',60,3),(1,2,'2026-07-06',40,10);
        """)
        query = "SELECT otif_pct,inspected,rejected FROM comparisons"
        self.assertEqual(db.execute(query).fetchone(), (0, 60, 3))
        db.execute("UPDATE scenarios SET decision='2026-07-07'")
        self.assertEqual(db.execute(query).fetchone(), (0, 100, 13))
        db.execute("UPDATE receipts SET arrived='2026-07-04' WHERE batch=2")
        self.assertEqual(db.execute(query).fetchone(), (100, 100, 13))
