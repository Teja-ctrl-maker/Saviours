"""Read a verified mock ERP snapshot without writing to it."""

from __future__ import annotations

from contextlib import closing
from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
from typing import Any

from .intake_models import IngestRequest

from backend import PROJECT_ROOT

ROOT = PROJECT_ROOT / "sourcing_demo"
REFERENCE_SOURCE = ROOT / "outputs/supplyguard_erp_relationships/supplyguard_erp_relationships.sqlite"
DEFAULT_REFERENCE = ROOT / "outputs/api/supplyguard_api_reference.sqlite"


class ReferenceUnavailable(RuntimeError):
    """The reference snapshot could not be read."""


class ReferenceMismatch(ValueError):
    """The submitted order or snapshot differs from the available ERP reference."""


def canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":"))


def order_set_key(orders: list[dict]) -> str:
    return sha256(canonical(sorted(order["po_id"] for order in orders)).encode()).hexdigest()


@dataclass(frozen=True)
class ReferenceCase:
    case_id: str
    purchase_orders: list[dict]
    erp_snapshot: dict


class ErpReference:
    def __init__(self, path: Path):
        self.path = path.resolve()

    def connect_read_only(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.path.as_uri() + "?mode=ro", uri=True, timeout=2)
        db.row_factory = sqlite3.Row
        return db

    def check_ready(self) -> None:
        with closing(self.connect_read_only()) as db:
            if db.execute("SELECT 1 FROM purchase_orders LIMIT 1").fetchone() is None:
                raise ReferenceUnavailable("ERP purchase-order table is empty.")
            if db.execute("SELECT 1 FROM benchmark_erp_cases LIMIT 1").fetchone() is None:
                raise ReferenceUnavailable("The benchmark ERP catalogue is empty.")

    def lookup(self, request: IngestRequest) -> ReferenceCase:
        submitted = request.model_dump(mode="json")
        orders = submitted["purchase_orders"]
        try:
            with closing(self.connect_read_only()) as db:
                row = db.execute(
                    """SELECT case_id, order_json, snapshot_json
                       FROM benchmark_erp_cases WHERE order_set_key = ?""",
                    (order_set_key(orders),),
                ).fetchone()
        except sqlite3.Error as error:
            raise ReferenceUnavailable("Read-only ERP data is unavailable.") from error
        if row is None:
            raise ReferenceMismatch("The requested PO set is absent from the configured ERP catalogue.")
        by_id = {order["po_id"]: order for order in json.loads(row["order_json"])}
        # Use the caller's row order so evidence pointers address the submitted order JSON.
        authoritative = [by_id[order["po_id"]] for order in orders]
        snapshot = json.loads(row["snapshot_json"])
        if canonical(authoritative) != canonical(orders) or canonical(snapshot) != canonical(submitted["erp_snapshot"]):
            raise ReferenceMismatch("Submitted orders or ERP data differ from the read-only reference.")
        return ReferenceCase(row["case_id"], authoritative, snapshot)
