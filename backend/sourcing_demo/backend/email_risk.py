"""Assess an email-linked ERP order using verified agreement and sourcing records."""

from contextlib import closing
from copy import deepcopy
from datetime import date
from decimal import Decimal
from functools import lru_cache
from io import BytesIO
import json
from pathlib import Path
import sqlite3
from typing import Annotated, Literal

from pydantic import Field
from pypdf import PdfReader

from ..scripts.calculate_erp_penalties import DEFAULT_DATA, calculate_order, money
from ..scripts.query_erp_relationships import linked_order
from ..scripts.select_alternate_supplier import allocate_rows, cheapest_plan

from .erp_reference import ErpReference
from .intake_models import IntakeModel, NonBlank
from .mitigation import THRESHOLD, normalize


class ReportedArrival(IntakeModel):
    day: date
    kind: Literal["REPORTED_RECEIPT", "ESTIMATED_ARRIVAL"]
    evidence_ref: Annotated[NonBlank, Field(max_length=512)]


class ReliefClaim(IntakeModel):
    state: Literal["NO_CLAIM", "CLAIMED"]
    event: str | None = None
    issuer_type: str | None = None
    onset_date: date | None = None
    buyer_received_on: date | None = None
    evidence_ref: str | None = None
    documented_attributable_days: Annotated[int, Field(ge=0, strict=True)] | None = None


class EmailRiskRequest(IntakeModel):
    po_id: Annotated[NonBlank, Field(max_length=64)]
    as_of_ist: date
    arrival: ReportedArrival | None = None
    complete_quantity_confirmed: bool = False
    claim: ReliefClaim | None = None
    outstanding_units: Annotated[int, Field(ge=0, strict=True)] | None = None


class InconsistentEvidence(ValueError):
    """The submitted evidence conflicts with the dates or quantities used by the order."""


class AgreementUnavailable(RuntimeError):
    """The applicable agreement register and PDF cannot support the calculation."""


@lru_cache(maxsize=8)
def read_agreement_register(content: bytes) -> dict:
    return json.loads(content)["agreements"]


@lru_cache(maxsize=32)
def verify_pdf_citations(content: bytes, expected_document: str, citations: tuple) -> None:
    # Verify the same bytes used as the cache key. A changed PDF or citation requires a fresh check.
    pages = [page.extract_text() for page in PdfReader(BytesIO(content)).pages]
    normalized = [normalize(page) for page in pages]
    for document, page_number, section, quote in citations:
        index = page_number - 1
        if (document != expected_document or not 0 <= index < len(pages)
                or not any(line.startswith(section + " ") for line in pages[index].splitlines())
                or normalize(quote) not in normalized[index]):
            raise AgreementUnavailable("An agreement citation could not be verified in the PDF.")


def checked_agreement(order: dict, directory: Path) -> dict:
    register = read_agreement_register((directory / "agreement_register.json").read_bytes())
    agreement = register[order["contract_id"]]
    document = agreement["agreement_pdf"]
    if (agreement["version"], document) != (order["agreement_version"], order["pdf_path"]):
        raise AgreementUnavailable("The register disagrees with the ERP agreement version or PDF.")
    citations = tuple((cite["document"], cite["page"], cite["section"], cite["quote"])
                      for cite in agreement["clause_references"].values())
    verify_pdf_citations((directory / document).read_bytes(), document, citations)
    # Do not allow a caller to mutate the agreement retained in the process cache.
    return deepcopy(agreement)


def assess_backup(context: dict, request: EmailRiskRequest, deadline: date) -> dict:
    stock = context["plant_linked_inventory"]
    options = context["plant_confirmed_quote_options"]
    result = {
        "status": "PENDING_ARRIVAL_EVIDENCE",
        "same_material_offers": context["same_material_alternate_offer_count"],
        "confirmed_on_time_offers": len(options),
        "linked_stock_units": sum(row["available_qty"] for row in stock) if stock else None,
        "inventory_evidence": [],
        "outstanding_units": request.outstanding_units,
        "allocations": [],
        "backup_cost_inr": None,
    }
    arrival = request.arrival
    if not arrival:
        return result
    if not request.complete_quantity_confirmed:
        if (arrival.kind != "ESTIMATED_ARRIVAL" or arrival.day <= deadline
                or not request.outstanding_units):
            return dict(result, status="PENDING_COMPLETE_DELIVERY_EVIDENCE")
        result["conditional_on_outstanding_at_deadline"] = True
    if arrival.kind == "REPORTED_RECEIPT" or arrival.day <= deadline:
        return dict(result, status="NOT_NEEDED", backup_cost_inr="0.00")
    if request.as_of_ist > deadline:
        return dict(result, status="DEADLINE_PASSED")
    if request.outstanding_units is None:
        return dict(result, status="PENDING_OUTSTANDING_QUANTITY")
    if request.outstanding_units == 0:
        return dict(result, status="NOT_NEEDED", backup_cost_inr="0.00")

    remaining = request.outstanding_units
    inventory = []
    for row in stock:
        allocated = min(row["available_qty"], remaining)
        if allocated:
            inventory.append(dict(row, allocated_units=allocated))
            remaining -= allocated
    result["inventory_evidence"] = inventory
    if not remaining:
        return dict(result, status="WAREHOUSE_COVERS", backup_cost_inr="0.00")
    offers = sorted((
        dict(row, confirmed_units=row["available_qty"], fixed_freight_paise=row["freight_paise"])
        for row in options
    ), key=lambda offer: (offer["supplier_id"], offer["quote_id"]))
    best = cheapest_plan(offers, remaining)
    if best is None:
        return dict(result, status="NO_VERIFIED_ON_TIME_PLAN")
    rank, selected, quantities = best
    allocations = allocate_rows(selected, quantities)
    for allocation, source in zip(allocations, selected, strict=True):
        allocation["evidence_ref"] = source["evidence_ref"]
    return dict(result, status="VERIFIED_PLAN", allocations=allocations,
                backup_cost_inr=money(Decimal(rank[0]) / 100))


def describe_risk(order: dict, penalty: dict, sourcing: dict, request: EmailRiskRequest,
                  variance: int | None, exposure: str | None, lower_bound: bool) -> dict:
    po = order["po_id"]
    arrival = request.arrival
    summary = [f"{po} covers {order['quantity']} {order['unit']} of {order['material_name']} "
               f"for {order['plant_id']}, due {order['delivery_deadline']}."]

    if arrival:
        relation = (f"{variance} calendar day(s) after" if variance > 0 else
                    f"{-variance} calendar day(s) before" if variance < 0 else "on")
        summary.append(f"The email {'receipt date' if arrival.kind == 'REPORTED_RECEIPT' else 'ETA'} "
                       f"of {arrival.day} is {relation} the ERP deadline.")
    if penalty["penalty_inr"] is not None:
        basis = "Actual-basis" if penalty["status"] == "ACTUAL_BASIS" else "Projected"
        summary.append(f"{basis} contract damages are INR {penalty['penalty_inr']} "
                       f"after {penalty['grace_days']} grace day(s) and {penalty['chargeable_days']} chargeable day(s).")
    if sourcing.get("conditional_on_outstanding_at_deadline") and sourcing["status"] == "WAREHOUSE_COVERS":
        summary.append("Verified warehouse stock can cover the outstanding units if they miss the deadline.")
    elif sourcing.get("conditional_on_outstanding_at_deadline") and sourcing["status"] == "VERIFIED_PLAN":
        summary.append("An on-time backup plan is available if the outstanding units miss the deadline.")
    if exposure is not None:
        qualifier = "at least " if lower_bound else ""
        summary.append(f"Estimated financial exposure is {qualifier}INR {exposure}.")

    if penalty["status"] == "PENDING_ARRIVAL_EVIDENCE":
        if arrival and arrival.kind == "REPORTED_RECEIPT" and order["status"] == "PARTIALLY_RECEIVED":
            action = "The ERP lists a partial receipt. Verify when the last outstanding units reached the plant."
        else:
            action = "Verify the actual receipt date or forecast date for the complete ordered quantity."
    elif penalty["status"] == "PENDING_FORCE_MAJEURE_EVIDENCE":
        action = "Verify whether force majeure was claimed and review the supporting records."
    elif exposure is not None and Decimal(exposure) > THRESHOLD:
        action = "Route the assessment for human review before making a procurement or penalty decision."
    elif sourcing["status"] == "PENDING_OUTSTANDING_QUANTITY":
        action = "Confirm the outstanding quantity before planning backup supply."
    elif sourcing["status"] == "DEADLINE_PASSED":
        action = "Agree on a recovery deadline and obtain current supply commitments."
    elif sourcing["status"] == "NO_VERIFIED_ON_TIME_PLAN":
        action = "Request plant-confirmed ETA, available quantity, and freight for backup quotes, and verify linked stock."
    elif sourcing["status"] in {"VERIFIED_PLAN", "WAREHOUSE_COVERS"}:
        action = "Review the verified backup plan and confirm availability before committing supply."
    elif arrival and arrival.kind == "REPORTED_RECEIPT":
        action = "Reconcile complete receipt and contract charges against the order record."
    else:
        action = "Monitor the complete-delivery ETA against the ERP deadline."

    deadline = date.fromisoformat(order["delivery_deadline"]).strftime("%d %B %Y").lstrip("0")
    order_context = f"PO {po} covers {order['quantity']} {order['unit']} of {order['material_name']} for {order['plant_id']}"
    reported_day = arrival.day.strftime("%d %B %Y").lstrip("0") if arrival else None
    if arrival and request.complete_quantity_confirmed and arrival.kind == "REPORTED_RECEIPT":
        update = (f"Thanks for the receipt update. The final delivery for PO {po} is recorded as {reported_day}, "
                  f"and I’m reconciling it against the {deadline} commitment.")
        request_text = "If your delivery record shows a different date, please send the proof of delivery so we can reconcile it."
    elif arrival and request.complete_quantity_confirmed:
        update = f"Thanks for the updated ETA of {reported_day}. {order_context}, with delivery due by {deadline}."
        request_text = ("Could you share your dispatch plan and tracking reference when available? "
                        "If a partial shipment can reach the plant sooner, please include its quantity and arrival date.")
    elif arrival and arrival.kind == "REPORTED_RECEIPT":
        update = f"Thanks for the receipt update dated {reported_day}. {order_context}, with delivery due by {deadline}."
        request_text = ("Could you confirm how many units reached the plant and when the final units arrived or are expected? "
                        "A delivery reference would help us match the update to the receipt record.")
    else:
        update = f"I’m following up on PO {po} for {order['material_name']} at {order['plant_id']}. "
        update += f"The {order['quantity']} {order['unit']} were due by {deadline}."
        if reported_day:
            update += f" Your update mentions {reported_day}."
        request_text = ("Could you confirm how many units are still open and when those units will reach the plant? "
                        "Please let us know if you can release any of the order sooner.")
    reply = f"Hello,\n\n{update}\n\n{request_text}\n\nThanks,\nProcurement team"
    return {"summary": " ".join(summary), "next_action": action, "draft_reply": reply}


def calculate_linked_damages(order: dict, agreement: dict, evidence: dict | None) -> dict:
    calculator_order = dict(
        order, source_sheet="Purchase_Orders", excel_row=order["source_excel_row"],
        unit_price_inr=money(Decimal(order["unit_price_paise"]) / 100),
        original_order_value_inr=money(Decimal(order["original_order_value_paise"]) / 100),
    )
    return calculate_order(calculator_order, agreement, evidence)


def load_email_context(reference: ErpReference, request: EmailRiskRequest) -> dict:
    with closing(reference.connect_read_only()) as db:
        return linked_order(db, request.po_id, request.as_of_ist.isoformat())


def validate_email_evidence(request: EmailRiskRequest, order: dict) -> None:
    issued_on = date.fromisoformat(order["order_date"])
    arrival = request.arrival
    if request.as_of_ist < issued_on or (arrival and arrival.day < issued_on):
        raise InconsistentEvidence("The analysis or arrival date precedes the ERP order date.")
    if arrival and arrival.kind == "REPORTED_RECEIPT" and arrival.day > request.as_of_ist:
        raise InconsistentEvidence("A reported receipt cannot occur after the analysis date.")
    if (arrival and arrival.kind == "ESTIMATED_ARRIVAL" and request.complete_quantity_confirmed
            and arrival.day < request.as_of_ist):
        raise InconsistentEvidence("The forecast is past the analysis date. Obtain a current ETA or confirm receipt.")
    if request.outstanding_units is not None and request.outstanding_units > order["quantity"]:
        raise InconsistentEvidence("Outstanding quantity exceeds the ERP ordered quantity.")
    if (arrival and arrival.kind == "REPORTED_RECEIPT" and request.complete_quantity_confirmed
            and request.outstanding_units not in (None, 0)):
        raise InconsistentEvidence("A confirmed complete receipt cannot have outstanding units.")
    if not arrival and request.complete_quantity_confirmed:
        raise InconsistentEvidence("Complete delivery confirmation requires an arrival date.")

    claim = request.claim
    if (arrival and request.complete_quantity_confirmed and claim and claim.state == "CLAIMED"
            and claim.buyer_received_on and claim.buyer_received_on > request.as_of_ist):
        raise InconsistentEvidence("The force-majeure notice was received after the analysis date.")


def email_penalty(request: EmailRiskRequest, order: dict, agreement: dict) -> dict:
    arrival = request.arrival
    if not arrival or not request.complete_quantity_confirmed:
        return calculate_linked_damages(order, agreement, None)
    claim = request.claim.model_dump(mode="json", exclude_none=True) if request.claim else None
    if claim and claim["state"] == "CLAIMED":
        claim["affected_po_id"] = request.po_id
    evidence = {
        "arrival_date": arrival.day.isoformat(),
        "arrival_basis": "ACTUAL_COMPLETE" if arrival.kind == "REPORTED_RECEIPT" else "FORECAST_COMPLETE",
        "arrival_evidence_ref": arrival.evidence_ref,
        "force_majeure": claim,
    }
    return calculate_linked_damages(order, agreement, evidence)


def assemble_email_risk(request: EmailRiskRequest, order: dict, penalty: dict, sourcing: dict) -> dict:
    arrival = request.arrival
    deadline = date.fromisoformat(order["delivery_deadline"])
    base, backup = penalty["penalty_inr"], sourcing["backup_cost_inr"]
    exposure = money(Decimal(base) + Decimal(backup or 0)) if base is not None else None
    lower_bound = base is not None and backup is None
    variance = (arrival.day - deadline).days if arrival else None
    reasons = []
    if exposure is not None and Decimal(exposure) > THRESHOLD:
        reasons.append("EXPOSURE_ABOVE_THRESHOLD")
    if base is None or backup is None:
        reasons.append("INCOMPLETE_FINANCIAL_EVIDENCE")
    return {
        "purchase_order": order,
        "as_of_ist": request.as_of_ist.isoformat(),
        "arrival": arrival.model_dump(mode="json") if arrival else None,
        "reported_date_variance_days": variance,
        "contract_penalty": penalty,
        "sourcing": sourcing,
        "financial_risk": {
            "currency": "INR", "exposure_inr": exposure, "exposure_is_lower_bound": lower_bound,
            "review_required": bool(reasons), "review_reasons": reasons, "review_threshold_inr": money(THRESHOLD),
        },
        "response": describe_risk(order, penalty, sourcing, request, variance, exposure, lower_bound),
    }


def assess_email_risk(reference: ErpReference, request: EmailRiskRequest, agreements_dir: Path = DEFAULT_DATA) -> dict:
    context = load_email_context(reference, request)
    order = context["purchase_order"]
    validate_email_evidence(request, order)
    agreement = checked_agreement(order, agreements_dir)
    penalty = email_penalty(request, order, agreement)
    sourcing = assess_backup(context, request, date.fromisoformat(order["delivery_deadline"]))
    return assemble_email_risk(request, order, penalty, sourcing)
