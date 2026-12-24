import json,uuid
import sqlite3
import os
from contextlib import AsyncExitStack, asynccontextmanager
from tempfile import TemporaryDirectory
from fastapi import FastAPI,Header,HTTPException,Response
from fastapi.responses import FileResponse,HTMLResponse
from pathlib import Path

from backend import PROJECT_ROOT
from backend.app.intelligence import router as intelligence_router
from secrets import token_urlsafe
from backend.app.db import approve_linked_disruption,check_ready,init_db,get,get_reports,find_submission,workspace_overview
from backend.app.schemas import IncidentIn,ApprovalIn,IncidentLookup
from backend.app.config import APPROVAL_API_KEY, DATABASE_PATH, database_storage
from backend.app.email_approvals import require_approval_key, router as email_approval_router
from backend.app.linked_disruptions import router as linked_disruptions_router
from backend.app.services import BackupPlanUnavailable, IncidentAlreadyReviewed, backup_options, matching_orders, run
from backend.app.what_if_demo import router as what_if_demo_router
from backend.sourcing_demo.backend.email_api import create_email_app
from backend.sourcing_demo.linked_erp import DATA, build_linked_reference
from backend.sourcing_demo.site import create_demo_app

@asynccontextmanager
async def lifespan(application: FastAPI):
    init_db()
    async with AsyncExitStack() as stack:
        if not os.environ.get("SUPPLYGUARD_DEMO_API_URL"):
            directory = stack.enter_context(TemporaryDirectory(prefix="supplyguard-what-if-"))
            demo = create_demo_app(Path(directory))
            await stack.enter_async_context(demo.router.lifespan_context(demo))
            application.state.what_if_demo_api = demo
        if not os.environ.get("SUPPLYGUARD_EMAIL_WORKFLOW_API_URL"):
            configured_reference = os.environ.get("SUPPLYGUARD_EMAIL_REFERENCE_DB_PATH")
            if not configured_reference:
                directory = stack.enter_context(TemporaryDirectory(prefix="supplyguard-linked-erp-"))
                reference = build_linked_reference(Path(directory) / "demo.sqlite")
            else:
                reference = Path(configured_reference)
            agreements = Path(os.environ.get("SUPPLYGUARD_EMAIL_AGREEMENTS_DIR") or DATA)
            approval_key = os.environ.get("SUPPLYGUARD_EMAIL_WORKFLOW_API_KEY") or APPROVAL_API_KEY or token_urlsafe(32)
            email_api = create_email_app(
                Path(DATABASE_PATH).with_name("supplyguard_email_workflow.sqlite"),
                reference, agreements, approval_key,
            )
            await stack.enter_async_context(email_api.router.lifespan_context(email_api))
            application.state.email_workflow_api = email_api
            application.state.email_workflow_key = approval_key
        try:
            yield
        finally:
            application.state.what_if_demo_api = None
            application.state.email_workflow_api = None
            application.state.email_workflow_key = None


app=FastAPI(title="SupplyGuard",version="3.0.0",lifespan=lifespan)
STATIC = PROJECT_ROOT / "frontend" / "railway"
app.include_router(intelligence_router)
app.include_router(what_if_demo_router)
app.include_router(email_approval_router)
app.include_router(linked_disruptions_router)
@app.get("/",response_class=HTMLResponse,include_in_schema=False)
def home():return (STATIC / "index.html").read_text(encoding="utf-8")
@app.get("/assets/incidents.js", include_in_schema=False)
def incident_tracking_script():
    return FileResponse(STATIC / "incidents.js", media_type="text/javascript")
@app.get("/assets/approvals.js", include_in_schema=False)
def approval_script():
    return FileResponse(STATIC / "approvals.js", media_type="text/javascript")
FINAL_AGREEMENTS = PROJECT_ROOT / "database" / "fixtures" / "erp_agreements"


def final_agreements():
    return json.loads((FINAL_AGREEMENTS / "agreement_register.json").read_text(encoding="utf-8"))["agreements"]


@app.get("/api/v1/contracts")
def list_final_contracts():
    return {"agreements": [
        {field: agreement[field] for field in
         ("agreement_id", "version", "effective_from", "effective_through", "terms", "clause_references")}
        for agreement in final_agreements().values()
    ]}


@app.get("/api/v1/contracts/{agreement_id}/pdf")
def final_contract_pdf(agreement_id: str):
    agreement = final_agreements().get(agreement_id)
    if agreement is None:
        raise HTTPException(404, "Final agreement not found.")
    path = FINAL_AGREEMENTS / agreement["agreement_pdf"]
    return FileResponse(path, media_type="application/pdf", filename=path.name, content_disposition_type="inline")


@app.get("/health")
def health():
    try:
        check_ready()
    except sqlite3.Error as error:
        raise HTTPException(503, "Incident database unavailable.") from error
    return {"status":"ok","service":"SupplyGuard","version":app.version,"database":"ready",
            "storage":database_storage()}
@app.get("/api/v1/overview")
def overview(response: Response, x_api_key: str | None = Header(None)):
    require_approval_key(x_api_key)
    response.headers["Cache-Control"] = "no-store"
    try:
        return workspace_overview()
    except sqlite3.Error as error:
        raise HTTPException(503, "Workspace incident database unavailable.") from error


@app.post("/api/v1/incidents/ingest")
def ingest(payload:IncidentIn,idempotency_key:str=Header(...,alias="Idempotency-Key")):
    saved = find_submission(idempotency_key, payload.model_dump())
    if saved is not None:
        return saved
    return run(payload, str(uuid.uuid4()), submission_key=idempotency_key)
@app.post("/api/v1/incidents/lookup")
def lookup_incidents(payload: IncidentLookup, response: Response):
    ids = list(dict.fromkeys(str(incident_id) for incident_id in payload.incident_ids))
    try:
        reports = get_reports(ids)
    except sqlite3.Error as error:
        raise HTTPException(503, "Incident database unavailable.") from error
    response.headers["Cache-Control"] = "no-store"
    return {"reports": reports}
@app.get("/api/v1/incidents/{incident_id}")
def status(incident_id:str):
    row=get(incident_id)
    if not row:raise HTTPException(404,"Incident not found")
    return json.loads(row["report"])


def pending_incident(incident_id):
    row = get(incident_id)
    if not row:
        raise HTTPException(404, "Incident not found")
    if row["status"] != "PAUSED_HITL_REQUIRED":
        raise HTTPException(409, "Incident is not awaiting approval")
    return IncidentIn.model_validate_json(row["request"]), json.loads(row["facts"])


@app.get("/api/v1/incidents/{incident_id}/backup-options")
def incident_backup_options(incident_id: str, response: Response):
    payload, facts = pending_incident(incident_id)
    if facts.get("po_linked"):
        raise HTTPException(409, "The linked ERP assessment already contains its verified sourcing decision.")
    selected = facts["selected"]
    options = backup_options(payload, selected, matching_orders(selected)) if selected else []
    response.headers["Cache-Control"] = "no-store"
    return {"options": options, "recommended_plan_id": options[0]["plan_id"] if options else None}


@app.post("/api/v1/incidents/{incident_id}/approve")
def approve(incident_id:str,payload:ApprovalIn,x_api_key:str|None=Header(None,alias="X-API-Key")):
    require_approval_key(x_api_key)
    row = get(incident_id)
    if row and json.loads(row["facts"]).get("po_linked"):
        return approve_linked_disruption(incident_id, payload.comment)
    request, facts = pending_incident(incident_id)
    try:
        return run(request, incident_id, facts, approved=True, backup_plan_id=payload.backup_plan_id)
    except BackupPlanUnavailable as error:
        raise HTTPException(409, "This backup option is no longer available. Reopen the incident to compare current options.") from error
    except IncidentAlreadyReviewed as error:
        raise HTTPException(409, "Incident is not awaiting approval") from error


# Dataset benchmark endpoints (standalone alternate-supplier engine)
from fastapi import Query
import csv as _csv

EVAL_ROOT = PROJECT_ROOT / "SupplyGuard_Alternate_Suppliers"
EVAL_DATA = EVAL_ROOT / "data" / "alternate_suppliers"
EVAL_RESULTS = EVAL_ROOT / "evaluation_results"

def _read_json(path):
    if not path.exists():
        raise HTTPException(404, f"Evaluation file not found: {path.name}. Run the dataset evaluation first.")
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise HTTPException(500, f"Could not read {path.name}: {exc}")

def _read_jsonl(path):
    if not path.exists():
        raise HTTPException(404, f"Dataset file not found: {path.name}")
    with path.open(encoding="utf-8") as stream:
        return [json.loads(line) for line in stream if line.strip()]

def _read_eval_rows():
    path = EVAL_RESULTS / "all_results.csv"
    if not path.exists():
        raise HTTPException(404, "Evaluation results not found. Run evaluation/run_dataset_eval.py first.")
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(_csv.DictReader(stream))

@app.get("/api/v1/evaluation/summary")
def evaluation_summary():
    summary = _read_json(EVAL_RESULTS / "summary.json")
    manifest_path = EVAL_DATA / "manifest.json"
    manifest = _read_json(manifest_path) if manifest_path.exists() else {}
    return {"summary": summary, "manifest": manifest}

@app.get("/api/v1/evaluation/scenarios")
def evaluation_scenarios(
    q: str = Query(default="", max_length=100),
    status_filter: str = Query(default="", alias="status", max_length=40),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0)
):
    rows = [{k: v for k, v in row.items() if k != "actual_plan_json"} for row in _read_eval_rows()]
    query = q.strip().lower()
    if query:
        rows = [r for r in rows if query in " ".join(str(v) for v in r.values()).lower()]
    if status_filter:
        rows = [r for r in rows if r.get("actual_status") == status_filter]
    total = len(rows)
    return {"total": total, "limit": limit, "offset": offset, "items": rows[offset:offset+limit]}

@app.get("/api/v1/evaluation/scenarios/{po_id}")
def evaluation_scenario_detail(po_id: str):
    rows = _read_eval_rows()
    result = next((r for r in rows if r.get("po_id", "").upper() == po_id.upper()), None)
    if result is None:
        raise HTTPException(404, "PO scenario not found")
    scenarios = _read_jsonl(EVAL_DATA / "scenarios.jsonl")
    expected = _read_jsonl(EVAL_DATA / "expected_plans.jsonl")
    offers = _read_jsonl(EVAL_DATA / "offers.jsonl")
    sid = result["scenario_id"]
    scenario = next((s for s in scenarios if s["scenario_id"] == sid and s["po_id"].upper() == po_id.upper()), None)
    if scenario is None:
        raise HTTPException(404, "Scenario source record not found")
    saved_actual = result.pop("actual_plan_json", None)
    return {
        "comparison": result,
        "actual_plan": json.loads(saved_actual) if saved_actual else None,
        "scenario": scenario,
        "expected_plan": next((p for p in expected if p["scenario_id"] == sid), None),
        "offers": [o for o in offers if o["scenario_id"] == sid]
    }
