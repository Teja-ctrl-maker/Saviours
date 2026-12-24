"""Phase 5A-E replay and independent failure controls."""

import sqlite3
import unittest
from backend.sourcing_demo.scripts import phase5 as p
from backend.sourcing_demo.scripts import disruption_events as sim
from backend.sourcing_demo.scripts.validate_phase5 import CHECKS, validate_stress


class Policy(unittest.TestCase):
    def test_buffers(self):
        self.assertEqual(sim.buffer_loss(7, 7, 80)[0], 0)
        self.assertEqual(sim.buffer_loss(8, 7, 80), (1, 80))

    def test_change_knowledge(self):
        c = dict(
            status="APPROVED",
            kind="EXTENSION",
            known="2026-12-02",
            effective="2026-12-04",
            new_due="2026-12-15",
        )
        due = "2026-12-10"
        self.assertEqual(sim.effective_due(due, c, "2026-12-03"), due)
        self.assertEqual(sim.effective_due(due, c, "2026-12-04"), c["new_due"])
        c["status"] = "REJECTED"
        self.assertEqual(sim.effective_due(due, c, "2026-12-04"), due)


@unittest.skipUnless((p.OUT / p.DB).exists(), "Build Phase 5 to include snapshot tests")
class Replay(unittest.TestCase):
    def setUp(self):
        self.db = p.connect()
        self.addCleanup(self.db.close)

    def test_unchanged_sources(self):
        self.assertEqual(
            tuple(self.db.execute("select * from metadata").fetchone())[3:],
            tuple(p.fingerprints().values()),
        )

    def test_visibility(self):
        ref = "HIST-000002"
        with self.assertRaises(LookupError):
            p.snapshot(self.db, ref, "2024-01-12")
        before = p.snapshot(self.db, ref, "2024-01-15")
        self.assertEqual(before["latest_promise"], "2024-01-27")
        on = p.snapshot(self.db, ref, "2024-01-16")
        self.assertEqual(
            (on["legal_due"], on["latest_promise"], on["received"]),
            ("2024-01-27", "2024-01-30", 0),
        )
        self.assertNotIn("delay_paise", on)
        self.assertNotIn("completed", on)

    def test_partial_batches(self):
        a = p.snapshot(self.db, "HIST-000002", "2024-01-30")
        self.assertEqual(
            (a["received"], a["quality_hold"], a["accepted"], a["in_transit"]),
            (220, 220, 0, 220),
        )
        b = p.snapshot(self.db, "HIST-000002", "2024-02-02")
        self.assertEqual((b["accepted"], b["rejected"], b["outstanding"]), (421, 19, 0))

    def test_concurrent_disruptions(self):
        row = self.db.execute(
            "select qty,affected,forecast_delay_days,projected_eta from order_report where po='SIM-000256'"
        ).fetchone()
        self.assertEqual(row["affected"], row["qty"])
        self.assertEqual(
            (row["forecast_delay_days"], row["projected_eta"]), (12, "2027-04-24")
        )
        self.assertEqual(
            self.db.execute(
                "select count(*) from links where po='SIM-000256'"
            ).fetchone()[0],
            2,
        )

    def test_cutoff(self):
        row = self.db.execute(
            "select * from order_status where status='AWAITING_RELEASE' limit 1"
        ).fetchone()
        state = p.snapshot(self.db, row["po"], sim.END)
        self.assertEqual(state["quality_hold"], row["quality_hold"])
        self.assertIsNone(state["dispatched"])
        self.assertIsNone(row["last_release"])

    def test_corruptions(self):
        copy = sqlite3.connect(":memory:")
        self.addCleanup(copy.close)
        self.db.backup(copy)
        for sql, name in [
            (
                "update impacts set legal_due='2030-01-01' where po='HIST-000002'",
                "timing",
            ),
            (
                "update propagation set exposed_days=1 where exposed_days=0",
                "buffer propagation",
            ),
            (
                "update impacts set affected=0 where po='SIM-000256'",
                "no duplicate exposure",
            ),
            (
                "update links set overlap_days=5 where basis='MONTHLY_ONLY'",
                "order exposure",
            ),
            (
                "update impacts set as_of='2024-01-15' where po='HIST-000002'",
                "promise visibility",
            ),
        ]:
            copy.execute(sql)
            self.assertIsNotNone(copy.execute(CHECKS[name]).fetchone(), name)
            copy.rollback()

    def test_independent_daily_check(self):
        validate_stress(self.db)
