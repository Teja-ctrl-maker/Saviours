"""Save PO-linked disruption assessments in the existing dashboard incident register."""

from datetime import date
from typing import Annotated, Literal
from uuid import uuid4

from fastapi import APIRouter, Header, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from backend.app.config import APPROVAL_API_KEY, HITL_CONFIDENCE_THRESHOLD
from backend.app.db import find_submission, save_submission
from backend.app.email_approvals import exchange, relay, workflow_client

router = APIRouter(prefix="/api/v1/incidents")
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class LinkedDisruptionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    po_id: Annotated[str, StringConstraints(strip_whitespace=True, to_upper=True, pattern=r"(?i)^PO-[A-Z0-9-]{1,50}$")]
    notice_text: Annotated[Text, Field(max_length=12000)]
    source_name: Annotated[Text, Field(max_length=512)]
    source_type: Literal["OFFICIAL", "ERP", "SUPPLIER", "UNVERIFIED"]
    as_of_ist: date
    arrival_day: date | None = None
    arrival_kind: Literal["REPORTED_RECEIPT", "ESTIMATED_ARRIVAL"] | None = None
    complete_quantity_confirmed: bool = False
    outstanding_units: Annotated[int, Field(strict=True, ge=0)] | None = None
    no_relief_claim_confirmed: bool = False

    @model_validator(mode="after")
    def validate_arrival(self):
        if (self.arrival_day is None) != (self.arrival_kind is None):
            raise ValueError("Enter both the delivery date and its basis.")
        if self.complete_quantity_confirmed and self.arrival_day is None:
            raise ValueError("Complete delivery confirmation requires a delivery date.")
        if (self.arrival_kind == "REPORTED_RECEIPT" and self.complete_quantity_confirmed
                and self.outstanding_units not in (None, 0)):
            raise ValueError("A confirmed complete receipt cannot have outstanding units.")
        return self

    def evidence(self) -> dict:
        arrival = None
        if self.arrival_day:
            arrival = {"day": self.arrival_day.isoformat(), "kind": self.arrival_kind, "evidence_ref": self.source_name}
        return {
            "po_id": self.po_id, "as_of_ist": self.as_of_ist.isoformat(), "arrival": arrival,
            "complete_quantity_confirmed": self.complete_quantity_confirmed, "outstanding_units": self.outstanding_units,
            "claim": {"state": "NO_CLAIM"} if self.no_relief_claim_confirmed else None,
        }


def incident_report(incident_id: str, payload: LinkedDisruptionIn, assessment: dict) -> dict:
    # The main register keeps its existing confidence policy. The shared model
    # supplies the amounts, the penalty citations and the financial review flags.
    confidence = {"OFFICIAL": 0.94, "ERP": 0.94, "SUPPLIER": 0.78, "UNVERIFIED": 0.78}[payload.source_type]
    financial_risk = assessment["financial_risk"]
    reasons = list(financial_risk["review_reasons"])
    if confidence < HITL_CONFIDENCE_THRESHOLD:
        reasons.append("LOW_EVIDENCE_CONFIDENCE")
    penalty = assessment["contract_penalty"]
    backup = assessment["sourcing"]
    order = assessment["purchase_order"]
    return {
        "incident_id": incident_id,
        "status": "PAUSED_HITL_REQUIRED" if reasons else "COMPLETED",
        "confidence_score": confidence,
        "affected_pos": [order["po_id"]],
        "purchase_order": {field: order[field] for field in (
            "po_id", "material_name", "plant_id", "delivery_deadline", "quantity", "unit",
        )},
        "source": {"name": payload.source_name, "authority": payload.source_type, "as_of_ist": payload.as_of_ist.isoformat()},
        "financial_breakdown": {
            "po_value": penalty["original_order_value_inr"], "base_penalty": penalty["penalty_inr"],
            "backup_cost": backup["backup_cost_inr"], "total_exposure": financial_risk["exposure_inr"],
            "exposure_is_lower_bound": financial_risk["exposure_is_lower_bound"], "per_po_penalties": [penalty],
        },
        "reported_date_variance_days": assessment["reported_date_variance_days"],
        "arrival": assessment["arrival"],
        "recommended_plan": backup,
        "citations": list(penalty["clause_references"].values()),
        "summary": assessment["response"]["summary"],
        "next_action": assessment["response"]["next_action"],
        "review": {"required": bool(reasons), "approved": False, "reasons": reasons},
    }


@router.post("/ingest-linked")
async def ingest_linked_disruption(
    payload: LinkedDisruptionIn, request: Request,
    idempotency_key: Annotated[str, Header(alias="Idempotency-Key", pattern=r"^[!-~]{1,128}$")],
):
    submitted = payload.model_dump(mode="json")
    saved = find_submission(idempotency_key, submitted, linked=True)
    if saved is not None:
        return saved
    async with workflow_client(request, APPROVAL_API_KEY) as client:
        outcome = await exchange(client, "POST", "/api/v1/email-risk/assess", json=payload.evidence())
    if not outcome.is_success:
        return relay(outcome)
    report = incident_report(str(uuid4()), payload, outcome.json())
    return save_submission(idempotency_key, submitted, {"po_linked": True}, report, linked=True)
