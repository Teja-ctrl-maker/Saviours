import unittest

from fastapi.testclient import TestClient

from backend.app.main import FINAL_AGREEMENTS, app


class FinalContractsTests(unittest.TestCase):
    def test_final_contracts_page_uses_the_bundled_agreements(self):
        client = TestClient(app)
        response = client.get("/api/v1/contracts")
        self.assertEqual(response.status_code, 200)
        agreements = {row["agreement_id"]: row for row in response.json()["agreements"]}
        self.assertEqual(set(agreements), {"MSA-ALPHA", "MSA-BETA", "MSA-GAMMA"})
        for letter, grace, notice in (("ALPHA", 2, 2), ("BETA", 1, 1), ("GAMMA", 0, 3)):
            with self.subTest(agreement=letter):
                item = agreements[f"MSA-{letter}"]
                self.assertEqual(item["version"], "1.0")
                self.assertEqual(item["terms"]["grace_days"], grace)
                self.assertEqual(item["terms"]["force_majeure"]["notice_days"], notice)
                pdf = client.get(f"/api/v1/contracts/MSA-{letter}/pdf")
                self.assertEqual(pdf.status_code, 200)
                self.assertEqual(pdf.headers["content-type"], "application/pdf")
                self.assertEqual(pdf.content, (FINAL_AGREEMENTS / "contracts" / f"msa-{letter.lower()}.pdf").read_bytes())
        self.assertEqual(client.get("/api/v1/contracts/UNKNOWN/pdf").status_code, 404)
