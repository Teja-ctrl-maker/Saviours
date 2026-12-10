"""Queue one exact reply from a completed LangGraph report and record delivery."""

from contextlib import closing, contextmanager
from datetime import UTC, datetime
import json
from pathlib import Path
import re
import sqlite3
from typing import Annotated

from pydantic import Field, StringConstraints, field_validator

from .email_risk import InconsistentEvidence
from .erp_reference import canonical
from .gmail_transport import GmailId, GmailParent, GmailReceipt, GmailTransport, GmailUnavailable
from .incident_store import RevisionConflict, fingerprint
from .intake_models import IntakeModel, NonBlank
from .supplier_reply import reply_review_evidence

_SOURCE = re.compile(r"Gmail message ([A-Za-z0-9_-]{1,128})")
_SCHEMA = """
CREATE TABLE IF NOT EXISTS gmail_deliveries (
    run_id TEXT PRIMARY KEY,
    plan_hash TEXT NOT NULL,
    plan TEXT NOT NULL,
    mailbox TEXT NOT NULL,
    parent_id TEXT NOT NULL,
    body_hash TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN (
        'PENDING_APPROVAL', 'APPROVED', 'SENDING', 'RECONCILIATION_REQUIRED', 'SENT'
    )),
    approved_by TEXT,
    approved_at_utc TEXT,
    sent_at_utc TEXT,
    sent_message_id TEXT,
    UNIQUE (mailbox, parent_id, body_hash)
)
"""


PlanHash = Annotated[str, StringConstraints(pattern=r"^[a-f0-9]{64}$")]


class ChatDraftReference(IntakeModel):
    draft_id: GmailId
    message_id: GmailId


class LlmReplyReview(IntakeModel):
    evidence_hash: PlanHash
    penalty_status: Annotated[NonBlank, Field(max_length=64)]
    backup_status: Annotated[NonBlank, Field(max_length=64)]
    penalty_analysis: Annotated[NonBlank, Field(max_length=1400)]
    backup_analysis: Annotated[NonBlank, Field(max_length=1400)]
    reply_rationale: Annotated[NonBlank, Field(max_length=1200)]


class PrepareGmailDelivery(IntakeModel):
    checkpoint_id: Annotated[NonBlank, Field(max_length=128)]
    chat_parent: GmailParent | None = None
    chat_draft: ChatDraftReference | None = None
    llm_review: LlmReplyReview | None = None
    reply_body: Annotated[str, Field(max_length=12000)] | None = None
    replace_plan_hash: PlanHash | None = None

    @field_validator("reply_body")
    @classmethod
    def validate_reply(cls, body):
        if body is not None and (not body.strip() or "\0" in body):
            raise ValueError("Enter a non-empty plain-text reply.")
        return body


class ApproveGmailDelivery(IntakeModel):
    plan_hash: PlanHash


def _utc() -> str:
    return datetime.now(UTC).isoformat()


def _hash(value: str) -> str:
    return fingerprint(value.encode("utf-8"))


def _bind_plan(plan: dict) -> str:
    digest = _hash(canonical(plan))
    plan["outbound_message_id"] = f"<{digest}@supplyguard.local>"
    return digest


class GmailDelivery:
    def __init__(self, database: Path, transport: GmailTransport):
        self.database = database
        self.transport = transport

    @contextmanager
    def _write(self):
        with closing(sqlite3.connect(self.database, timeout=5)) as db:
            db.row_factory = sqlite3.Row
            with db:
                db.execute(_SCHEMA)
                db.execute("BEGIN IMMEDIATE")
                yield db

    @staticmethod
    def _row(db, run_id: str):
        return db.execute("SELECT * FROM gmail_deliveries WHERE run_id = ?", (run_id,)).fetchone()

    @staticmethod
    def _view(row) -> dict:
        if row is None:
            raise LookupError("No Gmail delivery has been prepared for this run.")
        return {
            "plan": json.loads(row["plan"]), "plan_hash": row["plan_hash"], "status": row["status"],
            "approved_by": row["approved_by"], "approved_at_utc": row["approved_at_utc"],
            "sent_at_utc": row["sent_at_utc"], "sent_message_id": row["sent_message_id"],
        }

    def get(self, run_id: str) -> dict:
        return self._view(self._read(run_id))

    @contextmanager
    def _read_only(self):
        uri = self.database.resolve().as_uri() + "?mode=ro"
        with closing(sqlite3.connect(uri, uri=True, timeout=5)) as db:
            db.row_factory = sqlite3.Row
            table = db.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'gmail_deliveries'").fetchone()
            yield db if table is not None else None

    def _read(self, run_id: str):
        with self._read_only() as db:
            return self._row(db, run_id) if db is not None else None

    def pending_replies(self) -> list[dict]:
        with self._read_only() as db:
            if db is None:
                return []
            return [dict(row) for row in db.execute("""
                SELECT run_id, json_extract(plan, '$.subject') AS subject
                FROM gmail_deliveries WHERE status = 'PENDING_APPROVAL'
                ORDER BY rowid DESC
            """)]

    def status(self, run_id: str) -> dict:
        row = self._read(run_id)
        delivery = self._view(row) if row is not None else {"status": "NOT_PREPARED"}
        return dict(delivery, direct_ready=self.transport.ready)

    def prepare(self, workflow: dict, request: PrepareGmailDelivery) -> dict:
        run_id = workflow["run_id"]
        report = workflow["report"]
        if workflow["checkpoint_id"] != request.checkpoint_id:
            raise RevisionConflict("The report changed. Reopen the latest checkpoint to prepare delivery.")
        if workflow["status"] != "COMPLETED" or not report or not report["reply_draft"]:
            raise InconsistentEvidence("Complete the report and prepare a reply draft before requesting delivery.")
        body = report["reply_draft"] if request.reply_body is None else request.reply_body
        if report["source"]["historical_replay"] and not body.startswith("Hello,\n\nThis is a SupplyGuard test reply"):
            raise InconsistentEvidence("Historical messages require a test-labelled clarification draft for delivery.")
        original = _SOURCE.fullmatch(report["source"]["ref"])
        if not original:
            raise InconsistentEvidence("The saved evidence does not identify a Gmail message to reply to.")
        parent_id = original[1]
        if request.chat_parent and request.chat_parent.message_id != parent_id:
            raise InconsistentEvidence("The proposed Gmail message differs from the report evidence.")
        if request.chat_draft and not request.chat_parent:
            raise InconsistentEvidence("A ChatGPT draft must match a verified original message.")
        review = request.llm_review
        if review:
            if not request.chat_parent or request.reply_body is None:
                raise InconsistentEvidence("Provide the ChatGPT reply and its original message with the LLM review.")
            evidence = reply_review_evidence(workflow)
            if (review.evidence_hash != evidence["evidence_hash"] or review.penalty_status != evidence["penalty"]["status"]
                    or review.backup_status != evidence["backup"]["status"]):
                raise RevisionConflict("The LLM review does not match the saved penalty and backup assessment.")
        review_data = review.model_dump(mode="json") if review else None
        draft = request.chat_draft.model_dump(mode="json") if request.chat_draft else None
        provider = "chatgpt" if request.chat_parent else "gmail_api"

        with self._write() as db:
            existing = self._row(db, run_id)
        if existing:
            saved = self._view(existing)
            if saved["plan"]["provider"] != provider or (request.chat_parent
                    and saved["plan"]["parent"] != request.chat_parent.model_dump(mode="json")):
                raise RevisionConflict("This delivery is already bound to a verified Gmail thread and transport.")
            if request.replace_plan_hash:
                if provider != "chatgpt" or request.reply_body is None:
                    raise InconsistentEvidence("A replacement must contain the new ChatGPT Gmail reply.")
                return self._replace_pending_chat(run_id, request.replace_plan_hash, body, draft, review_data)
            if ((request.reply_body is not None and saved["plan"]["body"] != request.reply_body)
                    or (draft is not None and saved["plan"].get("chat_draft") != draft)
                    or (review_data is not None and saved["plan"].get("llm_review") != review_data)):
                raise RevisionConflict("A different exact reply is already prepared. Reload the saved preview.")
            return saved
        if request.replace_plan_hash:
            raise RevisionConflict("There is no pending reply to replace. Reload the saved preview.")

        parent = request.chat_parent or self.transport.parent(parent_id)
        mailbox = self.transport.mailbox or (parent.mailbox.lower() if request.chat_parent else "")
        if not mailbox or parent.mailbox.lower() != mailbox or parent.sender.lower() == mailbox:
            raise InconsistentEvidence("The reply must come from the configured company mailbox and target the original sender.")
        subject = parent.subject if parent.subject.lower().startswith("re:") else f"Re: {parent.subject}"
        plan = {"run_id": run_id, "checkpoint_id": workflow["checkpoint_id"], "provider": provider,
                "parent": parent.model_dump(mode="json"), "subject": subject, "body": body}
        if draft is not None:
            plan["chat_draft"] = draft
        if review_data is not None:
            plan["llm_review"] = review_data
        digest = _bind_plan(plan)
        with self._write() as db:
            db.execute("""
                INSERT INTO gmail_deliveries (run_id, plan_hash, plan, mailbox, parent_id, body_hash, status)
                VALUES (?, ?, ?, ?, ?, ?, 'PENDING_APPROVAL') ON CONFLICT DO NOTHING
            """, (run_id, digest, canonical(plan), parent.mailbox.lower(), parent_id, _hash(body)))
            row = self._row(db, run_id)
            if row is None:
                raise RevisionConflict("This exact reply already belongs to another workflow for the same Gmail message.")
            if row["plan_hash"] != digest:
                raise RevisionConflict("A different Gmail reply was already prepared for this run.")
            return self._view(row)

    def _replace_pending_chat(self, run_id: str, expected_hash: str, body: str, draft: dict | None,
                              review: dict | None) -> dict:
        with self._write() as db:
            saved = self._view(self._row(db, run_id))
            if saved["status"] != "PENDING_APPROVAL" or saved["plan_hash"] != expected_hash:
                raise RevisionConflict("The reply is no longer the pending preview. Reload it before making changes.")
            old_draft = saved["plan"].get("chat_draft")
            old_review = saved["plan"].get("llm_review")
            body_changed = saved["plan"]["body"] != body
            if not body_changed and (draft is None or draft == old_draft) and (review is None or review == old_review):
                return saved
            if old_draft is not None and draft is None:
                raise InconsistentEvidence("Verify the revised Gmail draft before replacing the preview.")
            if old_review is not None and review is None and body_changed:
                raise InconsistentEvidence("Review the penalty and backup evidence for the revised reply.")
            plan = dict(saved["plan"], body=body)
            if draft is not None:
                plan["chat_draft"] = draft
            if review is not None:
                plan["llm_review"] = review
            plan.pop("outbound_message_id")
            digest = _bind_plan(plan)
            try:
                db.execute("UPDATE gmail_deliveries SET plan = ?, plan_hash = ?, body_hash = ? WHERE run_id = ?",
                           (canonical(plan), digest, _hash(body), run_id))
            except sqlite3.IntegrityError as error:
                raise RevisionConflict("This exact reply already belongs to another workflow for the same Gmail message.") from error
            return self._view(self._row(db, run_id))

    def approve(self, run_id: str, request: ApproveGmailDelivery, actor: str) -> dict:
        with self._write() as db:
            current = self._view(self._row(db, run_id))
            if current["plan_hash"] != request.plan_hash:
                raise RevisionConflict("The reviewed text or thread no longer matches this delivery.")
            if (current["plan"]["provider"] == "gmail_api" and current["status"] in {"PENDING_APPROVAL", "APPROVED"}
                    and not self.transport.ready):
                raise GmailUnavailable("Connect the company Gmail account before approving delivery.")
            if current["status"] == "PENDING_APPROVAL":
                db.execute("UPDATE gmail_deliveries SET status = 'APPROVED', approved_by = ?, approved_at_utc = ? "
                           "WHERE run_id = ?", (actor, _utc(), run_id))
            current = self._view(self._row(db, run_id))
        if current["plan"]["provider"] == "gmail_api" and current["status"] == "APPROVED":
            return self._dispatch(run_id)
        return current

    def _claim(self, run_id: str, provider: str) -> dict:
        with self._write() as db:
            current = self._view(self._row(db, run_id))
            if current["plan"]["provider"] != provider or current["status"] != "APPROVED":
                raise RevisionConflict("Gmail delivery must be approved and unclaimed for this transport.")
            db.execute("UPDATE gmail_deliveries SET status = 'SENDING' WHERE run_id = ?", (run_id,))
            return self._view(self._row(db, run_id))

    def claim_chat(self, run_id: str) -> dict:
        return self._claim(run_id, "chatgpt")

    def _dispatch(self, run_id: str) -> dict:
        try:
            plan = self._claim(run_id, "gmail_api")["plan"]
        except RevisionConflict:
            # A concurrent request already claimed the one approved send.
            return self.get(run_id)
        try:
            receipt = self.transport.send(plan)
            return self._record_receipt(run_id, "gmail_api", receipt)
        except (GmailUnavailable, InconsistentEvidence):
            with self._write() as db:
                db.execute("UPDATE gmail_deliveries SET status = 'RECONCILIATION_REQUIRED' "
                           "WHERE run_id = ? AND status = 'SENDING'", (run_id,))
                return self._view(self._row(db, run_id))

    def _record_receipt(self, run_id: str, provider: str, receipt: GmailReceipt) -> dict:
        with self._write() as db:
            current = self._view(self._row(db, run_id))
            if current["plan"]["provider"] != provider or receipt.thread_id != current["plan"]["parent"]["thread_id"]:
                raise InconsistentEvidence("The Gmail receipt does not match the approved reply thread.")
            if current["status"] == "SENT" and current["sent_message_id"] == receipt.message_id:
                return current
            if current["status"] not in {"SENDING", "RECONCILIATION_REQUIRED"}:
                raise RevisionConflict("This Gmail delivery has no active send attempt to confirm.")
            db.execute("UPDATE gmail_deliveries SET status = 'SENT', sent_at_utc = ?, sent_message_id = ? "
                       "WHERE run_id = ?", (_utc(), receipt.message_id, run_id))
            return self._view(self._row(db, run_id))

    def record_chat_receipt(self, run_id: str, receipt: GmailReceipt) -> dict:
        return self._record_receipt(run_id, "chatgpt", receipt)

    def reconcile(self, run_id: str) -> dict:
        current = self.get(run_id)
        if current["plan"]["provider"] != "gmail_api" or current["status"] not in {"SENDING", "RECONCILIATION_REQUIRED"}:
            raise RevisionConflict("No unresolved direct Gmail send is available to check.")
        receipt = self.transport.reconcile(current["plan"])
        if receipt is None:
            return current
        return self._record_receipt(run_id, "gmail_api", receipt)
