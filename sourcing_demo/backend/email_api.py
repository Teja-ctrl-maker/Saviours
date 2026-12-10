"""Private API for supplier-email review and exact-message delivery."""

from contextlib import asynccontextmanager
import os
from pathlib import Path
from secrets import compare_digest
import sqlite3
from typing import Annotated
from uuid import UUID

from fastapi import Depends, FastAPI, Header, HTTPException, Response
from pypdf.errors import PyPdfError
from starlette.concurrency import run_in_threadpool

from ..scripts.query_erp_relationships import UnknownPurchaseOrder
from .email_risk import AgreementUnavailable, EmailRiskRequest, InconsistentEvidence, assess_email_risk
from .email_workflow import EmailWorkflow, EmailWorkflowReview, EmailWorkflowStart
from .erp_reference import ErpReference
from .gmail_delivery import ApproveGmailDelivery, GmailDelivery, PrepareGmailDelivery
from .gmail_transport import GMAIL_DELIVERY_TOKEN, GmailReceipt, GmailTransport, GmailUnavailable
from .incident_store import RevisionConflict, initialize
from .supplier_reply import reply_review_evidence


def email_workflow_result(operation, *arguments) -> dict:
    try:
        return operation(*arguments)
    except KeyError as error:
        raise HTTPException(503, "A linked ERP or agreement record is unavailable.") from error
    except (UnknownPurchaseOrder, LookupError) as error:
        raise HTTPException(404, str(error)) from error
    except RevisionConflict as error:
        raise HTTPException(409, str(error)) from error
    except InconsistentEvidence as error:
        raise HTTPException(422, str(error)) from error
    except GmailUnavailable as error:
        raise HTTPException(503, str(error)) from error
    except (sqlite3.Error, AgreementUnavailable, OSError, PyPdfError) as error:
        raise HTTPException(503, "Email workflow, ERP or agreement data is unavailable.") from error



def create_email_app(db_path: Path, reference_path: Path, agreements_path: Path, approval_key: str) -> FastAPI:
    if db_path.resolve() == reference_path.resolve():
        raise ValueError("Use separate files for the email workflow and read-only ERP reference.")
    reference = ErpReference(reference_path)
    workflow = EmailWorkflow(reference, db_path, agreements_path)
    approver_id = os.environ.get("SUPPLYGUARD_APPROVER_ID", "api-key-reviewer")
    gmail = GmailDelivery(db_path, GmailTransport(
        Path(os.environ.get("SUPPLYGUARD_GMAIL_DELIVERY_TOKEN", GMAIL_DELIVERY_TOKEN)),
        os.environ.get("SUPPLYGUARD_GMAIL_MAILBOX", ""),
        token_json=os.environ.get("SUPPLYGUARD_GMAIL_DELIVERY_TOKEN_JSON"),
    ))

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        await run_in_threadpool(initialize, db_path)
        yield

    def require_approval_key(
        supplied_key: Annotated[str | None, Header(alias="X-API-Key", max_length=512)] = None,
    ) -> None:
        if not approval_key:
            raise HTTPException(503, "Approval authentication is not configured.")
        if supplied_key is None or not compare_digest(supplied_key.encode(), approval_key.encode()):
            raise HTTPException(401, "Invalid approval API key.")

    app = FastAPI(title="SupplyGuard Email Workflow", lifespan=lifespan,
                  dependencies=[Depends(require_approval_key)])

    @app.post("/api/v1/email-risk/assess")
    def assess_email(payload: EmailRiskRequest) -> dict:
        return email_workflow_result(assess_email_risk, reference, payload, agreements_path)

    @app.post("/api/v1/email-workflows/{run_id}")
    def start_email_workflow(run_id: UUID, payload: EmailWorkflowStart) -> dict:
        return email_workflow_result(workflow.start, str(run_id), payload)

    @app.get("/api/v1/email-workflows/pending-replies")
    def get_pending_email_replies(response: Response) -> dict:
        response.headers["Cache-Control"] = "no-store"
        return {"replies": email_workflow_result(gmail.pending_replies)}

    @app.get("/api/v1/email-workflows/{run_id}")
    def get_email_workflow(run_id: UUID) -> dict:
        return email_workflow_result(workflow.get, str(run_id))

    @app.get("/api/v1/email-workflows/{run_id}/approval-preview")
    def get_email_approval_preview(run_id: UUID, response: Response) -> dict:
        response.headers["Cache-Control"] = "no-store"
        saved_workflow = email_workflow_result(workflow.get, str(run_id))
        delivery = email_workflow_result(gmail.status, str(run_id))
        return {"workflow": saved_workflow, "delivery": delivery}

    @app.get("/api/v1/email-workflows/{run_id}/reply-evidence")
    def get_reply_evidence(run_id: UUID, response: Response) -> dict:
        item = email_workflow_result(workflow.get, str(run_id))
        if item["status"] != "COMPLETED" or not item["report"]["reply_draft"]:
            raise HTTPException(409, "Complete the case review before requesting reply evidence.")
        response.headers["Cache-Control"] = "no-store"
        return reply_review_evidence(item)

    @app.post("/api/v1/email-workflows/{run_id}/review")
    def review_email_workflow(run_id: UUID, payload: EmailWorkflowReview) -> dict:
        return email_workflow_result(workflow.review, str(run_id), payload, approver_id)

    @app.post("/api/v1/email-workflows/{run_id}/historical-clarification")
    def prepare_historical_clarification(run_id: UUID) -> dict:
        return email_workflow_result(workflow.prepare_historical_clarification, str(run_id))

    @app.get("/api/v1/email-workflows/{run_id}/delivery")
    def get_gmail_delivery(run_id: UUID) -> dict:
        return email_workflow_result(gmail.status, str(run_id))

    @app.post("/api/v1/email-workflows/{run_id}/delivery")
    def prepare_gmail_delivery(run_id: UUID, payload: PrepareGmailDelivery) -> dict:
        saved_workflow = email_workflow_result(workflow.get, str(run_id))
        return email_workflow_result(gmail.prepare, saved_workflow, payload)

    @app.post("/api/v1/email-workflows/{run_id}/delivery/approve")
    def approve_gmail_delivery(run_id: UUID, payload: ApproveGmailDelivery) -> dict:
        return email_workflow_result(gmail.approve, str(run_id), payload, approver_id)

    @app.post("/api/v1/email-workflows/{run_id}/delivery/claim")
    def claim_gmail_delivery(run_id: UUID) -> dict:
        return email_workflow_result(gmail.claim_chat, str(run_id))

    @app.post("/api/v1/email-workflows/{run_id}/delivery/receipt")
    def record_gmail_receipt(run_id: UUID, payload: GmailReceipt) -> dict:
        return email_workflow_result(gmail.record_chat_receipt, str(run_id), payload)

    @app.post("/api/v1/email-workflows/{run_id}/delivery/reconcile")
    def reconcile_gmail_delivery(run_id: UUID) -> dict:
        return email_workflow_result(gmail.reconcile, str(run_id))

    return app
