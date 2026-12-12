"""Queue fictional supplier replies for website review without a mail transport."""

from contextlib import closing
from datetime import UTC, datetime
from hashlib import sha256
import json
from typing import Annotated

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, StringConstraints

from backend.app.db import db, get

Notes = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1400)]
PlanHash = Annotated[str, StringConstraints(pattern=r"^[a-f0-9]{64}$")]


class SampleReplyIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    subject: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160, pattern=r"^[^\r\n]+$")]
    body: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=12000)]
    penalty_analysis: Notes
    backup_analysis: Notes
    reply_rationale: Notes


class ApproveSampleIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    plan_hash: PlanHash


def pending_sample_replies():
    with closing(db()) as connection:
        return [dict(row) for row in connection.execute("""
            SELECT incident_id AS run_id, json_extract(plan, '$.subject') AS subject, 'sample' AS kind
            FROM sample_replies WHERE approved_at_utc IS NULL ORDER BY rowid
        """)]


def sample_source(incident):
    if incident is None or not json.loads(incident["facts"]).get("po_linked"):
        raise HTTPException(404, "The linked disruption report could not be found.")
    submitted = json.loads(incident["request"])
    report = json.loads(incident["report"])
    po_id = report["purchase_order"]["po_id"]
    if (submitted["source_name"] != f"DEMO-RECEIPT-{po_id}"
            or not submitted["notice_text"].startswith("Synthetic receipt for ")):
        raise HTTPException(422, "Only a fictional receipt case can be queued as a sample reply.")
    return report


def stage_sample_reply(incident_id: str, draft: SampleReplyIn) -> dict:
    report = sample_source(get(incident_id))
    sample_label = f"This is a SupplyGuard test reply for sample order {report['purchase_order']['po_id']}."
    if not draft.body.startswith(f"Hello,\n\n{sample_label}"):
        raise HTTPException(422, "The reply must identify the same fictional purchase order.")
    plan = {
        "provider": "sample", "subject": draft.subject, "body": draft.body,
        "llm_review": draft.model_dump(exclude={"subject", "body"}),
        "calculation": {
            "purchase_order": report["purchase_order"], "arrival": report["arrival"],
            "financial_breakdown": report["financial_breakdown"], "recommended_plan": report["recommended_plan"],
        },
    }
    encoded = json.dumps(plan, ensure_ascii=False, sort_keys=True)
    digest = sha256(encoded.encode()).hexdigest()
    with closing(db()) as connection, connection:
        connection.execute("BEGIN IMMEDIATE")
        existing = connection.execute("SELECT plan_hash FROM sample_replies WHERE incident_id = ?", (incident_id,)).fetchone()
        if existing is None:
            connection.execute("INSERT INTO sample_replies VALUES (?, ?, ?, NULL)", (incident_id, encoded, digest))
        elif existing["plan_hash"] != digest:
            raise HTTPException(409, "A different sample reply is already queued for this incident.")
    return sample_preview(incident_id)["delivery"]


def sample_preview(incident_id: str) -> dict | None:
    with closing(db()) as connection:
        row = connection.execute("SELECT * FROM sample_replies WHERE incident_id = ?", (incident_id,)).fetchone()
    if row is None:
        return None
    plan = json.loads(row["plan"])
    if "recovery" in plan:
        recovery = plan["recovery"]
        workflow = {"run_id": incident_id, "status": "COMPLETED",
                    "assessment": {"response": {"summary": recovery["summary"]}},
                    "report": {**plan["recovery"], "reply_draft": plan["body"]}}
        return {"workflow": workflow, "delivery": {"plan": plan, "plan_hash": row["plan_hash"],
                "direct_ready": False, "approved_at_utc": row["approved_at_utc"],
                "status": "SAMPLE_APPROVED" if row["approved_at_utc"] else "PENDING_APPROVAL"}}
    calc = plan["calculation"]
    incident = json.loads(get(incident_id)["report"])
    return {
        "workflow": {
            "run_id": incident_id, "status": "COMPLETED",
            "assessment": {
                "purchase_order": calc["purchase_order"],
                "contract_penalty": calc["financial_breakdown"]["per_po_penalties"][0],
                "sourcing": calc["recommended_plan"],
                "response": {"summary": incident["summary"]},
            },
            "report": {**incident, "reply_draft": plan["body"]},
        },
        "delivery": {
            "plan": plan, "plan_hash": row["plan_hash"], "direct_ready": False,
            "status": "SAMPLE_APPROVED" if row["approved_at_utc"] else "PENDING_APPROVAL",
            "approved_at_utc": row["approved_at_utc"],
        },
    }


def queue_recovery_reply(plan):
    from uuid import uuid4

    encoded = json.dumps(plan, ensure_ascii=False, sort_keys=True)
    digest = sha256(encoded.encode()).hexdigest()
    with closing(db()) as connection, connection:
        connection.execute("BEGIN IMMEDIATE")
        same = connection.execute("SELECT incident_id, approved_at_utc FROM sample_replies WHERE plan_hash = ?", (digest,)).fetchone()
        if same:
            return {"run_id": same["incident_id"], "status": "approved" if same["approved_at_utc"] else "pending"}
        run_id = str(uuid4())
        connection.execute("INSERT INTO sample_replies VALUES (?, ?, ?, NULL)", (run_id, encoded, digest))
    return {"run_id": run_id, "status": "pending"}


def approve_sample_reply(incident_id: str, expected_hash: str) -> dict:
    with closing(db()) as connection, connection:
        connection.execute("BEGIN IMMEDIATE")
        row = connection.execute("SELECT plan_hash FROM sample_replies WHERE incident_id = ?", (incident_id,)).fetchone()
        if row is None:
            raise HTTPException(404, "No sample reply was found.")
        if row["plan_hash"] != expected_hash:
            raise HTTPException(409, "The submitted approval does not match the saved sample reply.")
        connection.execute("""
            UPDATE sample_replies SET approved_at_utc = ? WHERE incident_id = ? AND approved_at_utc IS NULL
        """, (datetime.now(UTC).isoformat(), incident_id))
    return sample_preview(incident_id)["delivery"]
