from datetime import date
import unittest

from backend.sourcing_demo.backend.email_risk import EmailRiskRequest, ReportedArrival
from backend.sourcing_demo.backend.supplier_reply import draft_supplier_reply


ORDER = {
    "po_id": "PO-TEST", "material_name": "test motors", "plant_id": "PLANT-01",
    "delivery_deadline": "2026-11-14", "quantity": 100, "unit": "units",
}


class SupplierReplyTests(unittest.TestCase):
    def reply(self, excerpt, *, receipt=False, complete=False, outstanding=None):
        request = EmailRiskRequest(
            po_id=ORDER["po_id"], as_of_ist=date(2026, 11, 27),
            arrival=ReportedArrival(day=date(2026, 11, 27), evidence_ref="test notice",
                                    kind="REPORTED_RECEIPT" if receipt else "ESTIMATED_ARRIVAL"),
            complete_quantity_confirmed=complete, outstanding_units=outstanding,
        )
        return draft_supplier_reply(ORDER, request, {"excerpt": excerpt, "historical_replay": False},
                                    "PENDING_ARRIVAL_EVIDENCE", clarification=True)

    def test_same_po_and_disruption_yield_different_answers_to_different_questions(self):
        incident = "A stock count found fewer usable units than the booked quantity."
        due = self.reply(f"{incident} Could you confirm the PO deadline?")
        count = self.reply(f"{incident} How many units remain outstanding?", outstanding=40)
        self.assertIn("14 November 2026", due)
        self.assertNotIn("dispatch warehouse", due)
        self.assertIn("verified outstanding quantity is 40 units", count)
        self.assertNotIn("14 November 2026", count)

    def test_two_questions_get_answers_in_order_without_promising_a_slot(self):
        draft = self.reply("What is the original delivery deadline? Please confirm the dock slot.")
        self.assertLess(draft.index("14 November 2026"), draft.index("can’t confirm a dock slot"))
        self.assertNotIn("slot is booked", draft)

    def test_receipt_scope_is_qualified_and_quote_is_ignored(self):
        draft = self.reply("Can you confirm receipt?\n> Please confirm the penalty waiver.", receipt=True)
        self.assertIn("reports receipt on 27 November 2026", draft)
        self.assertIn("can’t yet confirm that it covered the full order", draft)
        self.assertNotIn("waiver", draft)

    def test_unknown_question_requests_clarification_without_a_delivery_script(self):
        draft = self.reply("Can you send the packaging artwork?")
        self.assertIn("clarify what you’d like us to confirm", draft)
        self.assertNotIn("tracking", draft)
        self.assertNotIn("27 November 2026", draft)

    def test_request_for_a_new_commitment_keeps_existing_date(self):
        draft = self.reply("Can you accept 27 November as the new delivery date?")
        self.assertIn("remains 14 November 2026", draft)
        self.assertNotIn("approved", draft)
