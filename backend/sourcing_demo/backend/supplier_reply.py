"""Answer the supplier's request using verified order details and the cited notice."""

import re
from datetime import date
from typing import TYPE_CHECKING

from .erp_reference import canonical
from .incident_store import fingerprint

if TYPE_CHECKING:
    from .email_risk import EmailRiskRequest


def reply_review_evidence(workflow: dict) -> dict:
    """Give the reply writer the saved reasoning inputs and a fingerprint of that exact report."""
    assessment = workflow["assessment"]
    order = assessment["purchase_order"]
    report = workflow["report"]
    evidence = {
        "checkpoint_id": workflow["checkpoint_id"],
        "decision": report["decision"],
        "notice": workflow["source"],
        "purchase_order": {name: order[name] for name in (
            "po_id", "material_name", "plant_id", "quantity", "unit", "status", "delivery_deadline",
        )},
        "arrival": assessment["arrival"],
        "reported_date_variance_days": assessment["reported_date_variance_days"],
        "penalty": assessment["contract_penalty"],
        "backup": assessment["sourcing"],
        "financial_risk": assessment["financial_risk"],
    }
    return {**evidence, "evidence_hash": fingerprint(canonical(evidence).encode("utf-8"))}


# Match specific phrases in the notice. If more than one cause matches, ask for
# the missing delivery evidence without assuming which disruption drove the delay.
DISRUPTIONS = (
    ("severe weather|heavy weather|weather alert",
     "You reported a weather interruption and a revised estimate of {day}.",
     "I’ve noted the {day} receipt reported after the weather interruption.",
     "Could you send the carrier's revised route or booking and the next confirmed movement date?",
     "Could you share the carrier's recovery or rebooking reference for that delivery?"),
    ("quality inspection|release check|inspection issue|batch discrepancy",
     "You reported a quality hold and gave {day} as the arrival estimate.",
     "Thanks for the quality hold update. Your message places the receipt on {day}.",
     "Could you confirm the batch on hold, the quantity affected, and the expected inspection release date?",
     "Could you share the inspection release reference and the batch quantity cleared for delivery?"),
    ("transport disruption|taken out of service|linehaul connection|transfer yard",
     "You reported a carrier interruption and gave {day} as the current estimate.",
     "The carrier interruption is noted, along with the reported receipt on {day}.",
     "Has a replacement vehicle been booked? Please share the new pickup time and carrier tracking reference.",
     "Could you share the carrier handover or replacement vehicle reference used for the completed delivery?"),
    ("inventory shortfall|fewer usable units|pick quantity is unavailable|shortfall after removing",
     "The latest estimate you shared is {day}. The stock shortfall leaves the quantity for that date open.",
     "I’ve noted the receipt you reported on {day} after the stock shortfall.",
     "How many units can the dispatch warehouse supply by the stated ETA, and when will the balance be ready?",
     "Could you confirm whether the dispatch warehouse supplied the balance from stock or in a separate shipment?"),
    ("documentation hold|missing shipment document|shipment papers for correction|mismatch in the transfer documents",
     "You flagged a shipment-document issue and gave {day} as the current estimate.",
     "The receiving date you gave is {day}. The corrected paperwork would help close out the clearance hold.",
     "Which clearance document needs correcting, and when can you provide the corrected reference?",
     "Could you share the corrected clearance document or reference used to release the shipment?"),
    ("production outage|supplying line stopped|equipment fault|line outage",
     "You reported a production interruption, with delivery currently estimated for {day}.",
     "I’ve noted the {day} receipt after the production outage. The batch records would show how the order was fulfilled.",
     "Could you confirm when the line can resume and how many units the next production batch will cover?",
     "Could you share the production batch reference or references that fulfilled the order after the outage?"),
    ("port closure|port gates are closed|stopped gate operations|terminal access was suspended",
     "You reported a port interruption and gave {day} as the arrival estimate.",
     "Thanks for the update after the port closure. The dock date you reported was {day}.",
     "Could you confirm the revised port clearance date and the onward booking for the container?",
     "Could you share the terminal release or gate-out reference so we can match it to the delivery?"),
    ("supplier dispatch delay|dispatch slot slipped|missed its assigned pickup|lost the first loading window",
     "I’ve noted the dispatch delay and the latest estimate of {day}.",
     "Your update puts receipt on {day}, following the missed dispatch slot.",
     "Could you provide the next confirmed loading slot and the dispatch reference when the carrier collects?",
     "Could you share the dispatch note and the actual pickup date for the shipment?"),
)


def _display_date(day: date) -> str:
    return day.strftime("%d %B %Y").lstrip("0")


REQUESTS = (
    ("deadline", r"\b(?:due date|deadline|delivery deadline|delivery commitment|required by|contractual date|when\b[^.?!]*\bdue)\b"),
    ("change", r"\b(?:extend|change|move|reschedule|accept)\b[^.?!]*\b(?:deadline|date|delivery|eta|extension|\d{1,2} [a-z]{3,9})\b|\bextension\b"),
    ("receipt", r"\b(?:proof of delivery|receipt|received|delivered in full|delivery completed)\b"),
    ("quantity", r"\b(?:how many|quantity|quantities|units|full order|outstanding|balance|shortfall)\b"),
    ("arrival", r"\b(?:eta|arrival|estimated delivery|revised delivery|when\b[^.?!]*\b(?:arrive|reach))\b"),
    ("dock", r"\b(?:dock|receiving)\b[^.?!]*\b(?:team|slot|booking)\b|\b(?:log|flag|hold|reserve|book)\b[^.?!]*\b(?:dock|receiving|slot)\b"),
    ("penalty", r"\b(?:penalt(?:y|ies)|liquidated damages|force majeure|waiv(?:e|er))\b"),
    ("destination", r"\b(?:which plant|which site|destination|where\b[^.?!]*\bdeliver)\b"),
    ("dispatch", r"\b(?:tracking|dispatch|pickup|carrier reference|shipment reference)\b"),
    ("order", r"\b(?:check|look up|review|confirm)\s+(?:purchase\s+)?order\b|\bwhich (?:item|material)\b"),
)
REQUEST_CUE = re.compile(r"\b(?:please|kindly|could you|can you|would you|will you|we need to know|let us know)\b", re.I)


def _requested_topics(excerpt: str) -> list[str]:
    """Recognize requests in the current message and skip quoted previous replies."""
    message = " ".join(line.strip() for line in excerpt.splitlines() if not line.lstrip().startswith(">"))
    topics = {}
    for sentence in re.findall(r"[^.!?]+[.!?]?", message.lower()):
        if not (sentence.endswith("?") or REQUEST_CUE.search(sentence)):
            continue
        found = sorted((match.start(), topic) for topic, pattern in REQUESTS if (match := re.search(pattern, sentence)))
        if not found:
            topics["unmatched"] = None
        for _, topic in found:
            topics[topic] = None
    return list(topics)


def _delivery_answer(request: "EmailRiskRequest", *, supplier_reported: bool) -> str:
    arrival = request.arrival
    if not arrival:
        return "I don’t have a verified delivery date for this order yet."
    day = _display_date(arrival.day)
    if arrival.kind == "REPORTED_RECEIPT":
        if request.complete_quantity_confirmed:
            return f"The complete order was received on {day}."
        receipt = "Your update reports receipt" if supplier_reported else "The latest record shows receipt"
        return f"{receipt} on {day}. I can’t yet confirm that it covered the full order."
    if request.complete_quantity_confirmed:
        return f"The current estimate for the full order is {day}."
    estimate = "The latest estimate you shared" if supplier_reported else "The latest verified estimate"
    return f"{estimate} is {day}. I can’t yet confirm that it covers the full order."


def _quantity_answer(order: dict, request: "EmailRiskRequest") -> str:
    ordered = f"The PO lists {order['quantity']:,} {order['unit']}."
    if request.outstanding_units is None:
        if request.arrival and request.arrival.kind == "REPORTED_RECEIPT" and request.complete_quantity_confirmed:
            return f"{ordered} The full quantity has been received."
        return f"{ordered} I don’t have a verified outstanding quantity."
    return f"{ordered} The verified outstanding quantity is {request.outstanding_units:,} {order['unit']}."


def draft_supplier_reply(order: dict, request: "EmailRiskRequest", source: dict, penalty_status: str,
                         *, clarification: bool) -> str:
    """Answer supported questions first. Use a case-specific follow-up when evidence is missing."""
    historical = source["historical_replay"]
    po = order["po_id"]
    deadline = _display_date(date.fromisoformat(order["delivery_deadline"]))
    arrival = request.arrival
    receipt = bool(arrival and arrival.kind == "REPORTED_RECEIPT")
    supplier_reported = bool(arrival and arrival.evidence_ref == source.get("ref", arrival.evidence_ref))
    delivery_line = _delivery_answer(request, supplier_reported=supplier_reported)
    excerpt = source.get("excerpt", "")
    current_notice = " ".join(line for line in excerpt.lower().splitlines() if not line.lstrip().startswith(">"))
    topics = _requested_topics(excerpt)
    normalized_notice = " ".join(current_notice.split())
    matching_causes = [cause for cause in DISRUPTIONS if re.search(cause[0], normalized_notice)]
    case_follow_up = None
    delivery_line_for_update = delivery_line
    if len(matching_causes) == 1:
        _, forecast_update, receipt_update, forecast_question, receipt_question = matching_causes[0]
        case_follow_up = receipt_question if receipt else forecast_question
        if supplier_reported and not request.complete_quantity_confirmed:
            update = receipt_update if receipt else forecast_update
            delivery_line_for_update = update.format(day=_display_date(arrival.day))

    order_line = f"{po} covers {order['material_name']} for {order['plant_id']}."
    answers = {
        "deadline": f"The delivery date on {po} is {deadline}.",
        "change": f"The delivery date on {po} remains {deadline}. Please send the proposed date for review.",
        "receipt": delivery_line if receipt else "I don’t have a verified receipt for this order.",
        "quantity": _quantity_answer(order, request),
        "arrival": delivery_line,
        "dock": "I can’t confirm a dock slot or that receiving has logged the change.",
        "penalty": "I can’t confirm a penalty decision or waiver in this reply. Any adjustment needs a separate review of the contract and supporting documents.",
        "destination": f"The delivery plant on {po} is {order['plant_id']}.",
        "dispatch": "I don’t have a verified dispatch or tracking reference. Please share the reference when it’s available.",
        "order": f"{order_line} The order was due on {deadline}.",
        "unmatched": "Could you clarify what you’d like us to confirm for this order?",
    }
    if "order" in topics and "destination" in topics:
        topics.remove("destination")
    paragraphs = list(dict.fromkeys(answers[topic] for topic in topics))
    if not topics or topics == ["order"] or "dock" in topics:
        if delivery_line_for_update not in paragraphs:
            paragraphs.append(delivery_line_for_update)
    operational_topics = {"order", "arrival", "receipt", "quantity", "dock", "dispatch"}
    if clarification and case_follow_up and (not topics or operational_topics.intersection(topics)):
        paragraphs.append(case_follow_up)
    elif clarification and (not topics or topics == ["order"]) and not request.complete_quantity_confirmed:
        if receipt:
            paragraphs.append("Could you share the proof of delivery and confirm whether it covered the full order?")
        elif request.outstanding_units is None:
            paragraphs.append("Could you confirm how many units are still outstanding and when the full balance will arrive?")
        else:
            paragraphs.append(f"Could you confirm when the remaining {request.outstanding_units:,} units will arrive?")
    if clarification and penalty_status == "PENDING_FORCE_MAJEURE_EVIDENCE" and "penalty" in topics:
        paragraphs.append("If you submitted a force majeure notice, please share its reference for the review.")

    intro = f"This is a SupplyGuard test reply for sample order {po}." if historical else f"Thanks for your note about {po}."
    sections = ["Hello,", intro, " ".join(paragraphs)]
    if historical:
        sections.append("This is a historical test. No shipment, purchase, or payment action is requested.")
    sections.append("Thanks,\nSupplyGuard Test Team" if historical else "Thanks,\nProcurement team")
    return "\n\n".join(sections)
