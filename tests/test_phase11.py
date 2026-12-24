import unittest
from importlib.util import find_spec


@unittest.skipUnless(
    find_spec("sklearn") and find_spec("pandas"), "offline ML environment required"
)
class Phase11(unittest.TestCase):
    def test_boundaries(self):
        from backend.sourcing_demo.scripts.phase11 import split

        self.assertEqual(split("2025-12-29", "2026-01-01"), "PURGED")
        self.assertEqual(split("2026-07-01", None), "CENSORED")
        self.assertEqual(split("2026-07-01", "2026-07-02"), "test")

    def test_replay(self):
        from backend.sourcing_demo.scripts import phase11 as m

        if not (m.OUT / m.DB).exists():
            self.skipTest("build phase 11")
        with m.closing(m.connect(True)) as d:
            m.validate(d, 6)
            b = m.load_model(d, "M1")
            data = m.pd.read_sql_query(
                "select o.*,p.forecast from predictions p join orders o using(id) where model='M1' and split='test' limit 50",
                d,
            )
            self.assertEqual(len(data), 50)
            m.np.testing.assert_allclose(
                m.estimate(b, data[b["columns"]]), data.forecast
            )
            self.assertFalse(
                d.execute(
                    "select 1 from communication join orders using(id) where latest>=day"
                ).fetchone()
            )
