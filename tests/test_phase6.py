import unittest
from importlib.util import find_spec
from contextlib import closing
from backend.sourcing_demo.scripts import phase6 as p


class Planning(unittest.TestCase):
    def test_capacity(self):
        self.assertEqual(p.availability.capacity_qty(25, 22, 45), 4)
        self.assertEqual(p.availability.capacity_qty(20, 22, 45), 0)

    @unittest.skipUnless(find_spec("scipy"), "SciPy needed for solver")
    def test_solver(self):
        offers = [
            dict(qty=q, price=c, usable=d, pack=5, moq=10, freight=f)
            for q, c, d, f in [(15, 2, "01", 4), (30, 3, "02", 5), (30, 1, "03", 0)]
        ]
        needs = [("01", 10), ("02", 25)]
        x, gap = p.opt.solve(offers, needs)
        self.assertEqual(x, [15, 10, 0])
        self.assertEqual(gap, 0)
        self.assertEqual(p.opt.score(offers, x, needs), p.opt.brute(offers, needs))
        self.assertEqual(p.opt.shortfall(offers, x, [("01", 20)]), 5)

    def test_empty(self):
        self.assertEqual(p.opt.score([], [], [("01", 15)]), (15, 0))


@unittest.skipUnless((p.OUT / p.DB).exists(), "Build Phase 6 first")
class Dataset(unittest.TestCase):
    def test_snapshot(self):
        with closing(p.connect()) as db:
            for name, s in p.CHECKS.items():
                self.assertIsNone(db.execute(s).fetchone(), name)

    def test_no_duplicate_bookings(self):
        with closing(p.connect()) as db:
            self.assertIsNone(
                db.execute(
                    "select resource,day,sum(minutes) from reservations group by resource,day having sum(minutes)>0 except select resource,day,booked from capacity where booked>0"
                ).fetchone()
            )

    def test_approved_only(self):
        with closing(p.connect()) as db:
            self.assertIsNone(
                db.execute(
                    "select plan from executions join decisions using(plan) where decision!='SIMULATED_APPROVAL' or review_required!=1"
                ).fetchone()
            )

    def test_benchmark(self):
        with closing(p.connect()) as db:
            self.assertEqual(
                db.execute(
                    "select count(*) from verification where reference_cost is not null"
                ).fetchone()[0],
                151,
            )
