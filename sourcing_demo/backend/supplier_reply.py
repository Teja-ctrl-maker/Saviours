"""Write supplier clarification replies from the case's cited evidence."""

import re
from datetime import date
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .email_risk import EmailRiskRequest


# Match specific phrases in the notice. If more than one cause matches, ask for
# the missing delivery evidence without assuming which disruption drove the delay.
FOLLOW_UPS = (
    (r"severe weather|heavy weather|weather alert",
     "Could you send the carrier's revised route or booking and the next confirmed movement date?",
     "Could you share the carrier's recovery or rebooking reference for that delivery?"),
    (r"quality inspection|release check|inspection issue|batch discrepancy",
     "Could you confirm the batch on hold, the quantity affected, and the expected inspection release date?",
     "Could you share the inspection release reference and the batch quantity cleared for delivery?"),
    (r"transport disruption|taken out of service|linehaul connection|transfer yard",
     "Has a replacement vehicle been booked? Please share the new pickup time and carrier tracking reference.",
     "Could you share the carrier handover or replacement vehicle reference used for the completed delivery?"),
    (r"inventory shortfall|fewer usable units|pick quantity is unavailable|shortfall after removing",
     "How many units can the dispatch warehouse supply by the stated ETA, and when will the balance be ready?",
     "Could you confirm whether the dispatch warehouse supplied the balance from stock or in a separate shipment?"),
    (r"documentation hold|missing shipment document|shipment papers for correction|mismatch in the transfer documents",
     "Which clearance document needs correcting, and when can you provide the corrected reference?",
     "Could you share the corrected clearance document or reference used to release the shipment?"),
    (r"production outage|supplying line stopped|equipment fault|line outage",
     "Could you confirm when the line can resume and how many units the next production batch will cover?",
     "Could you share the production batch reference or references that fulfilled the order after the outage?"),
    (r"port closure|port gates are closed|stopped gate operations|terminal access was suspended",
     "Could you confirm the revised port clearance date and the onward booking for the container?",
     "Could you share the terminal release or gate-out reference so we can match it to the delivery?"),
    (r"supplier dispatch delay|dispatch slot slipped|missed its assigned pickup|lost the first loading window",
     "Could you provide the next confirmed loading slot and the dispatch reference when the carrier collects?",
     "Could you share the dispatch note and the actual pickup date for the shipment?"),
)


def _display_date(day: date) -> str:
    return day.strftime("%d %B %Y").lstrip("0")


def draft_clarification(order: dict, request: "EmailRiskRequest", source: dict, penalty_status: str) -> str:
    """Ask only for evidence that would help resolve the reviewed case."""
    historical = source["historical_replay"]
    intro = "This is a SupplyGuard test reply for sample order " if historical else "I'm following up on "
    intro += f"{order['po_id']} for {order['material_name']} at {order['plant_id']}."
    deadline = _display_date(date.fromisoformat(order["delivery_deadline"]))
    intro += f" The order was due on {deadline}."

    arrival = request.arrival
    receipt = bool(arrival and arrival.kind == "REPORTED_RECEIPT")
    if arrival:
        day = _display_date(arrival.day)
        intro += f" Thanks for reporting receipt on {day}." if receipt else f" Thanks for the arrival estimate of {day}."

    questions = []
    if receipt and not request.complete_quantity_confirmed:
        questions.append("Could you share the proof of delivery and confirm whether that receipt covered the full order?")
    elif not receipt and not request.complete_quantity_confirmed:
        if request.outstanding_units is None:
            questions.append("Could you confirm how many units are still outstanding and when the full balance will arrive?")
        else:
            questions.append(f"Could you confirm when the remaining {request.outstanding_units} units will arrive?")

    excerpt = " ".join(source.get("excerpt", "").lower().split())
    matches = [after if receipt else before for pattern, before, after in FOLLOW_UPS if re.search(pattern, excerpt)]
    if len(matches) == 1:
        questions.extend(matches)
    if penalty_status == "PENDING_FORCE_MAJEURE_EVIDENCE":
        questions.append("Please confirm whether you submitted a force majeure notice and share its reference if you did.")
    if not questions:
        questions.append("Could you share the shipment or receipt reference so we can reconcile the order?")

    sections = ["Hello,", intro, "\n\n".join(questions)]
    if historical:
        sections.append("This is a historical test. No shipment, purchase, or payment action is requested.")
    sections.append("Thanks,\nSupplyGuard Test Team" if historical else "Thanks,\nProcurement team")
    return "\n\n".join(sections)
