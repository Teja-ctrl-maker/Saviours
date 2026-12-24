import sqlite3
import unittest

from backend.sourcing_demo.scripts.supplier_master import build, generate, read_rows, validate


class SupplierMasterTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cases = read_rows("scenarios")
        cls.offers = read_rows("offers")
        cls.data = generate(cls.cases, cls.offers)

    def setUp(self):
        self.db = build(self.data)
        self.addCleanup(self.db.close)

    def test_full_reconciliation(self):
        report = validate(self.db, self.cases, self.offers)
        self.assertEqual((report["matched_orders"], report["matched_quotes"]), (1500, 18989))
        self.assertEqual(report["distributions"]["network_role"], {"Direct": 500, "Upstream candidate": 200})
        self.assertIn("ALT-PO-000017", report["scenarios_with_common_parent_in_confirmed_service_rows"])

    def test_legacy_names_are_consistent(self):
        bad = dict(self.offers[0], company_name="Conflicting alias")
        with self.assertRaisesRegex(ValueError, "Inconsistent source name"):
            generate(self.cases, self.offers + [bad])

    def test_unknown_parent_and_future_verification_rejected(self):
        for field, value in [("parent_company_id", "GRP-9999"), ("last_verified_date", "2027-01-01")]:
            with self.assertRaises(sqlite3.IntegrityError):
                self.db.execute(f"UPDATE suppliers SET {field}=? WHERE supplier_id='SUP-0001'", (value,))

    def test_founding_after_onboarding_rejected(self):
        self.db.execute("UPDATE suppliers SET established_year=2026 WHERE supplier_id='SUP-0001'")
        with self.assertRaisesRegex(ValueError, "timeline"):
            validate(self.db, self.cases, self.offers)

    def test_missing_quote_rejected(self):
        self.db.execute("UPDATE category_evidence SET quote_count=quote_count-1 WHERE quote_count>0")
        with self.assertRaisesRegex(ValueError, "Evidence reconciliation"):
            validate(self.db, self.cases, self.offers)

    def test_common_ownership(self):
        pairs = self.db.execute("SELECT supplier_a,supplier_b,group_id FROM common_ownership").fetchall()
        expected = set()
        groups = {}
        for sid, gid in self.db.execute("SELECT supplier_id,parent_company_id FROM suppliers"):
            if gid:
                groups.setdefault(gid, []).append(sid)
        for gid, ids in groups.items():
            expected.update((a, b, gid) for a in ids for b in ids if a < b)
        self.assertEqual(set(pairs), expected)
        self.assertEqual(len(pairs), len(expected))

    def test_profile_relationships(self):
        self.assertFalse(self.db.execute("""SELECT 1 FROM suppliers WHERE
            (archetype='Small specialist' AND employee_count>=100) OR
            (archetype='Established manufacturer' AND established_year>2011) OR
            (network_role='Upstream candidate' AND onboarding_date IS NOT NULL)""").fetchall())
        self.assertFalse(self.db.execute("""SELECT 1 FROM category_evidence e JOIN suppliers USING(supplier_id)
            WHERE network_role!='Direct'""").fetchall())

    def test_seed_and_input_order(self):
        self.assertEqual(self.data, generate(self.cases[::-1], self.offers[::-1]))
        other = generate(self.cases, self.offers, seed=42)
        self.assertNotEqual(self.data["suppliers"], other["suppliers"])
        self.assertEqual(self.data["category_evidence"], other["category_evidence"])
