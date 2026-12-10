"""FastAPI routes for SupplyGuard's reference-backed incident workflow."""

from __future__ import annotations

from contextlib import asynccontextmanager, closing
import os
from pathlib import Path
import sqlite3
from time import sleep
from typing import Annotated
from uuid import UUID

from fastapi import FastAPI, Header, HTTPException, Response
from pypdf.errors import PyPdfError
from starlette.concurrency import run_in_threadpool

from . import what_if
from .erp_reference import DEFAULT_REFERENCE, ErpReference, ReferenceMismatch, ReferenceUnavailable, canonical
from .incident_store import (
    DEFAULT_DB, IdempotencyConflict, IncidentStore, StaleClaim,
    fingerprint, initialize,
)
from .intake_models import IngestRequest
from .workflow_models import IncidentResponse, MitigationReport
from .workflow_processor import WorkflowProcessor

FAILURE_HTTP_STATUS = {"ERP_REFERENCE_MISMATCH": 422, "INVALID_INCIDENT_EVIDENCE": 422,
                       "ERP_UNAVAILABLE": 503, "ANALYSIS_UNAVAILABLE": 503}
ERP_ATTEMPTS = 3


def fetch_reference(reference: ErpReference, payload: IngestRequest):
    for attempt in range(ERP_ATTEMPTS):
        try:
            return reference.lookup(payload)
        except ReferenceUnavailable:
            if attempt == ERP_ATTEMPTS - 1:
                raise
            sleep(0.02 * 2**attempt)


def incident_response(snapshot: dict) -> IncidentResponse:
    report = snapshot["report"]
    if report is not None:
        report = {field: value for field, value in report.items() if field != what_if.REFERENCE_FIELD}
    approval = None
    if snapshot["approved_by"] is not None:
        approval = {
            "revision": snapshot["report_revision"], "approved_by": snapshot["approved_by"],
            "approved_at_utc": snapshot["approved_at_utc"],
        }
    return IncidentResponse.model_validate({
        "incident_id": snapshot["incident_id"], "status": snapshot["status"],
        "revision": snapshot["current_revision"], "report": report,
        "approval_reasons": snapshot["approval_reasons"], "approval": approval, "error_code": snapshot["error_code"],
    })


def ingest_result(snapshot: dict, response: Response) -> IncidentResponse:
    status = snapshot["status"]
    if status == "PROCESSING":
        response.status_code = 202
    elif status == "FAILED":
        response.status_code = FAILURE_HTTP_STATUS[snapshot["error_code"]]
    return incident_response(snapshot)


def unavailable() -> HTTPException:
    return HTTPException(503, "Incident database unavailable. Retry with the same Idempotency-Key.")


def create_app(
    db_path: Path | None = None,
    reference_path: Path | None = None,
    processor: WorkflowProcessor | None = None,
) -> FastAPI:
    path = Path(db_path or os.environ.get("SUPPLYGUARD_DB_PATH", DEFAULT_DB))
    ref_path = Path(reference_path or os.environ.get("SUPPLYGUARD_REFERENCE_DB_PATH", DEFAULT_REFERENCE))
    if path.resolve() == ref_path.resolve():
        raise ValueError("The incident and read-only ERP databases must be different files.")
    store = IncidentStore(path)
    reference = ErpReference(ref_path)
    analyzer = processor or WorkflowProcessor()

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        await run_in_threadpool(initialize, path)
        yield

    app = FastAPI(title="SupplyGuard What-if", lifespan=lifespan)

    @app.get("/health")
    def health() -> dict[str, str]:
        try:
            with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=2)) as db:
                db.execute("SELECT incident_id FROM incidents LIMIT 1").fetchone()
        except sqlite3.Error as error:
            raise HTTPException(503, "Incident database unavailable.") from error
        try:
            reference.check_ready()
        except (sqlite3.Error, ReferenceUnavailable) as error:
            raise HTTPException(503, "ERP reference unavailable.") from error
        if not analyzer.contracts.is_dir() or not any(analyzer.contracts.glob("msa_*.pdf")):
            raise HTTPException(503, "Contract PDFs unavailable.")
        return {"status": "ready", "incident_database": "ready", "erp_reference": "ready", "contracts": "ready"}

    @app.post(
        "/api/v1/incidents/ingest", response_model=IncidentResponse,
        responses={
            202: {"description": "The existing request is still processing."},
            409: {"description": "This Idempotency-Key belongs to different request data."},
            422: {"description": "Invalid input, evidence or ERP reference mismatch."},
            503: {"description": "Incident store, ERP reference or document access unavailable."},
        },
    )
    def ingest(
        payload: IngestRequest,
        response: Response,
        idempotency_key: Annotated[str, Header(alias="Idempotency-Key", pattern=r"^[!-~]{1,128}$")],
    ) -> IncidentResponse:
        content_hash = fingerprint(canonical(payload.model_dump(mode="json")).encode("utf-8"))
        try:
            claim = store.claim_ingest(idempotency_key, content_hash)
        except IdempotencyConflict as error:
            raise HTTPException(409, str(error)) from error
        except sqlite3.Error as error:
            raise unavailable() from error

        try:
            if claim.lease_token is None:
                snapshot = store.get(claim.incident_id)
            else:
                try:
                    authoritative = fetch_reference(reference, payload)
                    result = MitigationReport.model_validate(analyzer.process(payload, authoritative))
                except ReferenceMismatch:
                    snapshot = store.mark_failed(claim.incident_id, claim.lease_token, "ERP_REFERENCE_MISMATCH")
                except ReferenceUnavailable:
                    snapshot = store.mark_failed(claim.incident_id, claim.lease_token, "ERP_UNAVAILABLE")
                except (ValueError, KeyError, AssertionError, StopIteration, PyPdfError):
                    snapshot = store.mark_failed(claim.incident_id, claim.lease_token, "INVALID_INCIDENT_EVIDENCE")
                except OSError:
                    snapshot = store.mark_failed(claim.incident_id, claim.lease_token, "ANALYSIS_UNAVAILABLE")
                else:
                    report = result.model_dump(mode="json")
                    report[what_if.REFERENCE_FIELD] = {
                        "purchase_orders": authoritative.purchase_orders,
                        "erp_snapshot": authoritative.erp_snapshot,
                    }
                    snapshot = store.store_report(claim.incident_id, claim.lease_token, report)
        except StaleClaim:
            try:
                snapshot = store.get(claim.incident_id)
            except sqlite3.Error as error:
                raise unavailable() from error
        except sqlite3.Error as error:
            raise unavailable() from error
        return ingest_result(snapshot, response)

    @app.get("/api/v1/incidents/{incident_id}", response_model=IncidentResponse)
    def get(incident_id: UUID) -> IncidentResponse:
        try:
            return incident_response(store.get(str(incident_id)))
        except LookupError as error:
            raise HTTPException(404, "Incident not found.") from error
        except sqlite3.Error as error:
            raise HTTPException(503, "Incident database unavailable.") from error

    @app.post(
        "/api/v1/incidents/{incident_id}/what-if",
        response_model=what_if.WhatIfResponse,
        responses={
            404: {"description": "Incident not found."},
            409: {"description": "Incident has no saved scenario inputs."},
            422: {"description": "Invalid scenario or unsupported saved evidence."},
            503: {"description": "Incident database unavailable."},
        },
    )
    def compare_scenarios(incident_id: UUID, payload: what_if.WhatIfRequest) -> what_if.WhatIfResponse:
        try:
            snapshot = store.get(str(incident_id))
        except LookupError as error:
            raise HTTPException(404, "Incident not found.") from error
        except sqlite3.Error as error:
            raise HTTPException(503, "Incident database unavailable.") from error
        report = snapshot["report"]
        if report is None:
            raise HTTPException(409, "The incident needs a saved mitigation report before running scenarios.")
        if what_if.REFERENCE_FIELD not in report:
            raise HTTPException(409, "This report predates scenario inputs. Re-ingest using a new Idempotency-Key.")
        try:
            return what_if.compare(incident_id, snapshot["current_revision"], report, payload)
        except what_if.ScenarioInputError as error:
            raise HTTPException(422, {"code": "INVALID_SCENARIO", "message": str(error)}) from error
        except (ValueError, KeyError, StopIteration) as error:
            raise HTTPException(422, {"code": "UNSUPPORTED_EVIDENCE",
                                      "message": "The saved incident evidence cannot support scenario analysis."}) from error

    return app
