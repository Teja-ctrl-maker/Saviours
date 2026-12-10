"""Build the read-only procurement reference used by a fresh demo checkout."""

from contextlib import closing
import json
from pathlib import Path
import sqlite3

from backend import PROJECT_ROOT

DATA = PROJECT_ROOT / "database" / "fixtures" / "erp_agreements"
ORDER_FIELDS = (
    "po_id", "supplier_id", "company_name", "material_id", "material_name", "unit", "plant_id",
    "status", "order_date", "delivery_deadline", "quantity", "unit_price_paise",
    "original_order_value_paise", "contract_id", "agreement_version", "pdf_path", "master_contract_id",
    "master_contract_version", "master_contract_matches", "source_excel_row",
)


def build_linked_reference(path: Path) -> Path:
    with (DATA / "demo_po_reference.jsonl").open(encoding="utf-8") as source:
        rows = [json.loads(line) for line in source if line.strip()]
    with closing(sqlite3.connect(path)) as db, db:
        fields = ", ".join(ORDER_FIELDS)
        placeholders = ", ".join("?" for _ in ORDER_FIELDS)
        db.execute(f"CREATE TABLE po_supplier_agreement ({fields}, PRIMARY KEY(po_id))")
        db.executemany(f"INSERT INTO po_supplier_agreement VALUES ({placeholders})",
                       [tuple(row[field] for field in ORDER_FIELDS) for row in rows])
        db.execute("CREATE TABLE alternate_quote_candidates_by_po (po_id)")
        db.executemany("INSERT INTO alternate_quote_candidates_by_po VALUES (?)",
                       [(row["po_id"],) for row in rows for _ in range(row["candidate_count"])])
        db.execute("CREATE INDEX alternate_by_po ON alternate_quote_candidates_by_po(po_id)")
        # The generated ERP has candidate quotes but no verified plant observations or linked stock.
        db.execute("""CREATE TABLE plant_quote_observations (
            po_id, destination_plant_id, delivery_deadline, quote_id, supplier_id, company_name, material_id,
            available_qty, unit_price_paise, quote_valid_until, observed_on, promised_arrival, freight_paise, evidence_ref
        )""")
        db.execute("""CREATE TABLE plant_linked_stock (
            po_id, plant_id, inventory_id, warehouse_id, material_id, available_qty, last_updated, effective_from, evidence_ref
        )""")
    return path
