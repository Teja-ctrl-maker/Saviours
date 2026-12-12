"""Durable LangGraph workflow for email evidence, ERP review, and reply drafts."""

from contextlib import contextmanager
from copy import deepcopy
from datetime import UTC, date, datetime
from pathlib import Path
import re
from threading import Lock
from typing import Annotated, Literal, TypedDict

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt
from langsmith import tracing_context
from pydantic import Field, model_validator

from ..scripts.calculate_erp_penalties import DEFAULT_DATA

from .email_risk import (
    EmailRiskRequest, InconsistentEvidence, ReliefClaim, ReportedArrival, assemble_email_risk,
    assess_backup, checked_agreement, email_penalty, load_email_context, validate_email_evidence,
)
from .erp_reference import ErpReference, canonical
from .incident_store import RevisionConflict, fingerprint
from .intake_models import IntakeModel, NonBlank, Units
from .supplier_reply import draft_supplier_reply

_DATE = re.compile(r"\b(?:\d{4}-\d{2}-\d{2}|\d{1,2} [A-Za-z]{3,9} \d{4}|[A-Za-z]{3,9} \d{1,2}, \d{4})\b")
_DATE_FORMS = ("%Y-%m-%d", "%d %b %Y", "%d %B %Y", "%b %d, %Y", "%B %d, %Y")


class EmailWorkflowStart(IntakeModel):
    po_id: Annotated[NonBlank, Field(max_length=64)]
    as_of_ist: date
    source_ref: Annotated[NonBlank, Field(max_length=512)]
    excerpt: Annotated[str, Field(max_length=1000)] = ""
    arrival: ReportedArrival | None = None
    historical_replay: bool = False


class EmailReviewEvidence(IntakeModel):
    as_of_ist: date
    arrival: ReportedArrival | None = None
    complete_quantity_confirmed: bool = False
    claim: ReliefClaim | None = None
    outstanding_units: Units | None = None


class EmailWorkflowReview(IntakeModel):
    checkpoint_id: Annotated[NonBlank, Field(max_length=128)]
    action: Literal["REASSESS", "APPROVE", "REQUEST_EVIDENCE", "REJECT"]
    evidence: EmailReviewEvidence | None = None
    note: Annotated[str, Field(max_length=1000)] = ""

    @model_validator(mode="after")
    def evidence_matches_action(self):
        if (self.action == "REASSESS") != (self.evidence is not None):
            raise ValueError("Provide evidence only when asking to reassess the case.")
        return self


class EmailState(TypedDict, total=False):
    input: dict
    input_hash: str
    source: dict
    risk_request: dict
    disruption: dict
    context: dict
    mrp: dict
    agreement: dict
    penalty: dict
    assessment: dict
    trace: list[str]
    reviews: list[dict]
    decision: str
    report: dict


def _risk_request(state: EmailState) -> EmailRiskRequest:
    return EmailRiskRequest.model_validate(state["risk_request"])


def _excerpt_dates(excerpt: str) -> set[date]:
    dates = set()
    for text in _DATE.findall(excerpt):
        for form in _DATE_FORMS:
            try:
                dates.add(datetime.strptime(text, form).date())
                break
            except ValueError:
                continue
    return dates


def _detect_disruption(state: EmailState) -> dict:
    submitted = EmailWorkflowStart.model_validate(state["input"])
    arrival = submitted.arrival
    if arrival and (arrival.evidence_ref != submitted.source_ref or arrival.day not in _excerpt_dates(submitted.excerpt)):
        raise InconsistentEvidence("The reported arrival date must appear in the cited email excerpt.")
    request = EmailRiskRequest(po_id=submitted.po_id.upper(), as_of_ist=submitted.as_of_ist, arrival=arrival)
    return {
        "risk_request": request.model_dump(mode="json"),
        "source": {"ref": submitted.source_ref, "excerpt": submitted.excerpt,
                   "historical_replay": submitted.historical_replay},
        "disruption": {"arrival_kind": arrival.kind if arrival else "UNCONFIRMED",
                       "reported_date": arrival.day.isoformat() if arrival else None},
        "trace": ["detect_disruption"],
    }


def _calculate_impact(state: EmailState) -> dict:
    return {
        "penalty": email_penalty(_risk_request(state), state["context"]["purchase_order"], state["agreement"]),
        "trace": state["trace"] + ["calculate_impact"],
    }


def _optimize_suppliers(state: EmailState) -> dict:
    request = _risk_request(state)
    order = state["context"]["purchase_order"]
    sourcing = assess_backup(state["context"], request, date.fromisoformat(order["delivery_deadline"]))
    assessment = assemble_email_risk(request, order, state["penalty"], sourcing)
    return {"assessment": assessment, "trace": state["trace"] + ["optimize_suppliers"]}


def _approve_decision(state: EmailState) -> dict:
    risk = state["assessment"]["financial_risk"]
    if not risk["review_required"]:
        return {"decision": "POLICY_CLEARED", "trace": state["trace"] + ["approve_decision"]}

    reviewed = interrupt({"stage": "approve_decision", "reasons": risk["review_reasons"]})
    action = reviewed["action"]
    updates = {"decision": action, "reviews": state["reviews"] + [reviewed],
               "trace": state["trace"] + ["approve_decision"]}
    if action == "REASSESS":
        updates["risk_request"] = dict(state["risk_request"], **reviewed["evidence"])
    return updates


def _after_review(state: EmailState) -> str:
    return "analyze_mrp" if state["decision"] == "REASSESS" else "generate_report"


def _generate_report(state: EmailState) -> dict:
    decision = state["decision"]
    assessment = state["assessment"]
    reply = None
    if decision != "REJECT":
        reply = draft_supplier_reply(
            assessment["purchase_order"], _risk_request(state), state["source"], assessment["contract_penalty"]["status"],
            clarification=decision == "REQUEST_EVIDENCE",
        )
    trace = state["trace"] + ["generate_report"]
    return {"report": {
        "decision": decision, "generated_at_utc": datetime.now(UTC).isoformat(),
        "source": state["source"], "disruption": state["disruption"], "mrp": state["mrp"],
        "approval_history": state["reviews"],
        "assessment": _public_assessment(assessment), "reply_draft": reply, "stages": trace,
    }, "trace": trace}


def _public_assessment(assessment: dict) -> dict:
    visible = deepcopy(assessment)
    visible["response"].pop("draft_reply", None)
    return visible


class EmailWorkflow:
    def __init__(self, reference: ErpReference, database: Path, agreements_path: Path = DEFAULT_DATA):
        self.reference = reference
        self.database = database
        self.agreements_path = agreements_path
        # Serialize checkpoint reads and mutations across requests in the local API worker.
        self._lock = Lock()
        graph = StateGraph(EmailState)
        graph.add_node("detect_disruption", _detect_disruption)
        graph.add_node("analyze_mrp", self._analyze_mrp)
        graph.add_node("retrieve_contracts", self._retrieve_contracts)
        graph.add_node("calculate_impact", _calculate_impact)
        graph.add_node("optimize_suppliers", _optimize_suppliers)
        graph.add_node("approve_decision", _approve_decision)
        graph.add_node("generate_report", _generate_report)
        graph.add_edge(START, "detect_disruption")
        graph.add_edge("detect_disruption", "analyze_mrp")
        graph.add_edge("analyze_mrp", "retrieve_contracts")
        graph.add_edge("retrieve_contracts", "calculate_impact")
        graph.add_edge("calculate_impact", "optimize_suppliers")
        graph.add_edge("optimize_suppliers", "approve_decision")
        graph.add_conditional_edges("approve_decision", _after_review, ["analyze_mrp", "generate_report"])
        graph.add_edge("generate_report", END)
        self._builder = graph

    @contextmanager
    def _operation(self):
        with self._lock, tracing_context(enabled=False), SqliteSaver.from_conn_string(str(self.database)) as checkpointer:
            yield self._builder.compile(checkpointer=checkpointer)

    def _retrieve_contracts(self, state: EmailState) -> dict:
        order = state["context"]["purchase_order"]
        return {"agreement": checked_agreement(order, self.agreements_path),
                "trace": state["trace"] + ["retrieve_contracts"]}

    def _analyze_mrp(self, state: EmailState) -> dict:
        request = _risk_request(state)
        context = load_email_context(self.reference, request)
        order = context["purchase_order"]
        validate_email_evidence(request, order)
        stock = context["plant_linked_inventory"]
        available = sum(row["available_qty"] for row in stock) if stock else None
        units = request.outstanding_units
        deadline = date.fromisoformat(order["delivery_deadline"])
        variance = (request.arrival.day - deadline).days if request.arrival else None
        disruption = {
            "arrival_kind": request.arrival.kind if request.arrival else "UNCONFIRMED",
            "reported_date": request.arrival.day.isoformat() if request.arrival else None,
            "arrival_evidence_ref": request.arrival.evidence_ref if request.arrival else None,
            "late_against_erp_deadline": variance > 0 if variance is not None else None,
        }
        return {"context": context, "disruption": disruption, "mrp": {
            "required_order_units": order["quantity"], "material_id": order["material_id"],
            "plant_id": order["plant_id"], "required_by": deadline.isoformat(),
            "erp_order_status": order["status"], "outstanding_units": units,
            "verified_linked_stock_units": available,
            "units_after_verified_stock": max(0, units - available) if units is not None and available is not None else None,
            "date_variance_days": variance,
        }, "trace": state["trace"] + ["analyze_mrp"]}

    @staticmethod
    def _config(run_id: str) -> dict:
        return {"configurable": {"thread_id": f"email-workflow:{run_id}"}}

    @staticmethod
    def _view(run_id: str, snapshot) -> dict:
        state = snapshot.values
        if not state.get("input_hash"):
            raise LookupError("Email workflow not found.")
        report = state.get("report")
        status = "PAUSED_HITL_REQUIRED" if snapshot.interrupts else "IN_PROGRESS"
        if report:
            status = "REJECTED" if report["decision"] == "REJECT" else "COMPLETED"
        return {
            "run_id": run_id, "status": status, "checkpoint_id": snapshot.config["configurable"]["checkpoint_id"],
            "next_stage": snapshot.next[0] if snapshot.next else None, "stages": state.get("trace", []),
            "source": state.get("source"), "disruption": state.get("disruption"), "mrp": state.get("mrp"),
            "assessment": _public_assessment(state["assessment"]) if "assessment" in state else None,
            "review_reasons": snapshot.interrupts[0].value["reasons"] if snapshot.interrupts else [],
            "report": report,
        }

    def start(self, run_id: str, payload: EmailWorkflowStart) -> dict:
        config = self._config(run_id)
        serialized = payload.model_dump(mode="json")
        digest = fingerprint(canonical(serialized).encode("utf-8"))
        with self._operation() as graph:
            snapshot = graph.get_state(config)
            existing = snapshot.values.get("input_hash")
            if existing is not None:
                if existing != digest:
                    raise RevisionConflict("This workflow ID already belongs to different email evidence.")
                if snapshot.next and not snapshot.interrupts:
                    graph.invoke(None, config, durability="sync")
            else:
                graph.invoke({"input": serialized, "input_hash": digest, "reviews": []}, config, durability="sync")
            return self._view(run_id, graph.get_state(config))

    def get(self, run_id: str) -> dict:
        with self._operation() as graph:
            return self._view(run_id, graph.get_state(self._config(run_id)))

    def prepare_historical_clarification(self, run_id: str) -> dict:
        workflow = self.get(run_id)
        if not workflow["source"]["historical_replay"]:
            raise InconsistentEvidence("Only a historical test case can use this draft preparation route.")
        if workflow["status"] == "COMPLETED" and workflow["report"]["decision"] == "REQUEST_EVIDENCE":
            return workflow
        if workflow["status"] != "PAUSED_HITL_REQUIRED" or workflow["review_reasons"] != ["INCOMPLETE_FINANCIAL_EVIDENCE"]:
            raise RevisionConflict("This case needs a reviewer decision before a draft can be prepared.")
        review = EmailWorkflowReview(
            checkpoint_id=workflow["checkpoint_id"],
            action="REQUEST_EVIDENCE",
            note="Prepare the historical test clarification for the pending reply queue.",
        )
        return self.review(run_id, review, "historical-test-preparation")

    def review(self, run_id: str, review: EmailWorkflowReview, actor: str) -> dict:
        config = self._config(run_id)
        with self._operation() as graph:
            snapshot = graph.get_state(config)
            current = self._view(run_id, snapshot)
            if current["status"] != "PAUSED_HITL_REQUIRED" or review.checkpoint_id != current["checkpoint_id"]:
                raise RevisionConflict("This review no longer matches the paused checkpoint. Reload the case.")
            if (review.action == "APPROVE" and "INCOMPLETE_FINANCIAL_EVIDENCE" in current["review_reasons"]):
                raise InconsistentEvidence("Missing financial evidence. Reassess with verified inputs or request clarification.")
            decision = review.model_dump(mode="json")
            if review.evidence:
                state = snapshot.values
                evidence = decision["evidence"]
                if evidence["arrival"] is None:
                    evidence.pop("arrival")
                updated = EmailRiskRequest.model_validate(dict(state["risk_request"], **evidence))
                if updated == _risk_request(state):
                    raise InconsistentEvidence("Enter new verified evidence before reassessing.")
                validate_email_evidence(updated, state["context"]["purchase_order"])
            decision.update(actor=actor, reviewed_at_utc=datetime.now(UTC).isoformat())
            graph.invoke(Command(resume=decision), config, durability="sync")
            return self._view(run_id, graph.get_state(config))
