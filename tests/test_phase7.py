import unittest
from contextlib import closing
from backend.sourcing_demo.scripts import phase7 as finance


class FinanceTests(unittest.TestCase):
    def test_money(self):
        self.assertEqual(finance.rounded(-3, 2), -2)
        self.assertEqual(finance.rounded(3, 2), 2)
        with self.assertRaises(ValueError):
            finance.rounded(1, 0)

    def test_tail(self):
        self.assertEqual(finance.tail([7]), (7, 7, 7))
        self.assertEqual(finance.tail(range(1, 101)), (51, 95, 98))

    @unittest.skipUnless(
        (finance.OUT / finance.DB).exists(), "Build synthetic finance first"
    )
    def test_snapshot(self):
        with closing(finance.connect()) as db:
            for n in range(1, 5):
                finance.validate(db, n)
            self.assertEqual(
                db.execute("select count(*) from decisions").fetchone()[0], 9241
            )
            self.assertFalse(
                db.execute("""select d.incident from decisions d join scenarios s on d.scenario=s.id
            where d.incident!=s.incident or s.mode!=d.choice or s.mode not in ('WAIT','RETAIN')
            or (s.mode='RETAIN' and d.status='SCREENED')""").fetchone()
            )
            self.assertFalse(
                db.execute(
                    "select incident from scenarios group by incident having count(*)!=14"
                ).fetchone()
            )
            db.execute(
                "create temp table decisions as select * from main.decisions limit 1"
            )
            with self.assertRaises(ValueError):
                finance.validate(db, 4)
