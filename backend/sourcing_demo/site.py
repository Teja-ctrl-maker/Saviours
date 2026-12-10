"""Load the synthetic ERP reference and serve the sourcing dashboard."""

from contextlib import closing
from datetime import date, timedelta
from base64 import b64encode
import json
from pathlib import Path
import sqlite3

from fastapi.staticfiles import StaticFiles

from backend import PROJECT_ROOT

from .backend.erp_reference import canonical, order_set_key
from .backend.intake_models import IngestRequest
from .backend.main import create_app
from .backend.workflow_processor import WorkflowProcessor

FIXTURE = PROJECT_ROOT / "data" / "what_if" / "development" / "inputs" / "SG-74105218" / "request.json"
CATALOG_SCHEMA = """
    CREATE TABLE benchmark_erp_cases (
        case_id TEXT PRIMARY KEY,
        split TEXT NOT NULL CHECK (split IN ('development', 'validation', 'holdout')),
        order_set_key TEXT NOT NULL UNIQUE,
        order_json TEXT NOT NULL CHECK (json_valid(order_json)),
        snapshot_json TEXT NOT NULL CHECK (json_valid(snapshot_json))
    )
"""


def load_demo_payload() -> dict:
    payload = json.loads(FIXTURE.read_text(encoding="utf-8"))
    for notice in payload["notices"]:
        path = FIXTURE.parent / notice.pop("path")
        if path.suffix == ".pdf":
            notice.update(format="pdf", pdf_base64=b64encode(path.read_bytes()).decode("ascii"))
        else:
            notice.update(format="text", text=path.read_text(encoding="utf-8"))
    payload["erp_snapshot"] = json.loads((FIXTURE.parent / payload["erp_snapshot"]).read_text(encoding="utf-8"))
    return payload


def prepare_demo(workspace: Path) -> tuple[Path, dict]:
    payload = load_demo_payload()
    order = next(po for po in payload["purchase_orders"] if po["po_id"] == "SG-74105218-P4572-1")
    order["quantity"] = 100
    deadline = order["backup_deadline"]
    early = (date.fromisoformat(deadline) - timedelta(days=1)).isoformat()
    suppliers = [
        ("A", 100, deadline, "100.00", "established", 99, 98),
        ("B", 70, early, "112.00", "established", 96, 94),
        ("C", 100, deadline, "106.00", "new", 85, 90),
        ("D", 100, early, "101.00", "new", 90, 94),
        ("E", 100, early, "103.00", "established", 92, 78),
    ]
    offers = [
        {"vendor_id": vendor, "available_units": units, "arrival_date": arrival, "unit_price": price,
         "currency": "INR", "fixed_freight": "0.00", "item_id": order["item_id"],
         "destination_id": order["destination_id"]}
        for vendor, units, arrival, price, _, _, _ in suppliers
    ]
    assessments = [
        {"vendor_id": vendor, "company_relationship": relationship, "trust_score": trust,
         "reliability_score": reliability, "source_reference": "Synthetic procurement scorecard DEMO-01"}
        for vendor, _, _, _, relationship, trust, reliability in suppliers
    ]
    payload["erp_snapshot"].update(vendor_offers=offers, warehouse_stock=[])
    normalized = IngestRequest.model_validate(payload).model_dump(mode="json")
    reference = workspace / "reference.sqlite"
    with closing(sqlite3.connect(reference)) as copy, copy:
        copy.execute("CREATE TABLE purchase_orders (po_id TEXT PRIMARY KEY)")
        copy.executemany("INSERT INTO purchase_orders VALUES (?)",
                         [(row["po_id"],) for row in normalized["purchase_orders"]])
        copy.execute(CATALOG_SCHEMA)
        copy.execute("INSERT INTO benchmark_erp_cases VALUES (?, ?, ?, ?, ?)",
                     ("SG-74105218", "development", order_set_key(normalized["purchase_orders"]),
                      canonical(normalized["purchase_orders"]), canonical(normalized["erp_snapshot"])))

    return reference, {
        "intake": payload,
        "trusted_vendor_id": "A",
        "deadline": deadline,
        "quantity": order["quantity"],
        "default_delay_days": 1,
        "sourcing_policy": {
            "approved_vendor_ids": ["A", "B", "C", "E"],
            "supplier_assessments": assessments,
            "min_trust_score": 80,
            "min_reliability_score": 85,
            "max_relationship_premium_inr": "300.00",
        },
    }


def create_demo_app(workspace: Path):
    reference, demo = prepare_demo(workspace)
    app = create_app(workspace / "incidents.sqlite", reference,
                     processor=WorkflowProcessor(staging=workspace / "staging"))

    @app.get("/demo/fixture", include_in_schema=False)
    def fixture():
        return demo

    app.mount("/", StaticFiles(directory=PROJECT_ROOT / "frontend" / "what_if", html=True), name="sourcing-demo")
    return app
