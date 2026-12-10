"""Read one linked ERP order and sourcing evidence without using future observations."""
from datetime import date
import argparse
import json
from pathlib import Path
import sqlite3

DEFAULT_DB = Path(__file__).resolve().parents[3] / "sourcing_demo/outputs/supplyguard_erp_relationships/supplyguard_erp_relationships.sqlite"


class UnknownPurchaseOrder(ValueError):
    """The referenced ID is missing from the workbook-backed ERP source."""


QUOTE_SQL = """
WITH last_observation AS (
    SELECT candidate.*, ROW_NUMBER() OVER (PARTITION BY quote_id ORDER BY observed_on DESC) AS position
    FROM plant_quote_observations AS candidate
    WHERE po_id = :po AND observed_on <= :as_of
)
SELECT quote_id, supplier_id, company_name, material_id, destination_plant_id, available_qty, unit_price_paise,
       freight_paise, observed_on, promised_arrival, quote_valid_until, evidence_ref
FROM last_observation
WHERE position = 1 AND available_qty > 0 AND quote_valid_until >= :as_of
  AND promised_arrival BETWEEN :as_of AND delivery_deadline
ORDER BY unit_price_paise, supplier_id, quote_id
"""

STOCK_SQL = """
WITH latest AS (
    SELECT stock.*, ROW_NUMBER() OVER (
        PARTITION BY warehouse_id, material_id ORDER BY last_updated DESC, effective_from DESC
    ) AS position
    FROM plant_linked_stock AS stock
    WHERE po_id = :po AND last_updated <= :as_of AND effective_from <= :as_of
)
SELECT inventory_id, warehouse_id, plant_id, material_id, available_qty, last_updated, effective_from, evidence_ref
FROM latest
WHERE position = 1 AND available_qty > 0
ORDER BY warehouse_id, material_id
"""


def linked_order(connection, po_id, as_of):
    if date.fromisoformat(as_of).isoformat() != as_of:
        raise ValueError("Use YYYY-MM-DD for the as-of date.")
    parameters = {"po": po_id, "as_of": as_of}
    connection.row_factory = sqlite3.Row
    order = connection.execute("SELECT * FROM po_supplier_agreement WHERE po_id = :po", parameters).fetchone()
    if order is None:
        raise UnknownPurchaseOrder(f"Unknown purchase order: {po_id}.")
    options = [dict(row) for row in connection.execute(QUOTE_SQL, parameters)]
    stock = [dict(row) for row in connection.execute(STOCK_SQL, parameters)]
    alternate_count = connection.execute(
        "SELECT COUNT(*) FROM alternate_quote_candidates_by_po WHERE po_id = :po", parameters
    ).fetchone()[0]
    return {
        "purchase_order": dict(order), "as_of_ist": as_of, "same_material_alternate_offer_count": alternate_count,
        "plant_confirmed_quote_options": options, "plant_linked_inventory": stock,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    parser.add_argument("--po", required=True)
    parser.add_argument("--as-of", required=True)
    options = parser.parse_args()
    connection = sqlite3.connect(options.db.resolve().as_uri() + "?mode=ro", uri=True)
    try:
        print(json.dumps(linked_order(connection, options.po, options.as_of), indent=2))
    finally:
        connection.close()
