"""Build and verify SupplyGuard's offline Phase 2 dataset. Run from the project root."""

import hashlib
import json
import sqlite3
from pathlib import Path
from tempfile import TemporaryDirectory

if __package__:
    from . import (
        facilities,
        geography,
        supplier_history,
        supplier_master,
        supplier_operations,
    )
else:
    import facilities
    import geography
    import supplier_history
    import supplier_master
    import supplier_operations

OUTPUT = supplier_master.ROOT / "outputs/phase2"
SEED = supplier_master.SEED
EXPORTS = """site_directory shared_infrastructure financial_indicators eligibility
    buyer_relationships material_quality sourcing_concentration common_inputs benchmark_context facility_resilience upstream_exposure transfer_review supplier_history_as_of_po""".split()

CHECKS = {
    "quality unit": """SELECT supplier_id FROM material_quality q JOIN materials m USING(material_id)
        WHERE q.unit!=m.unit OR q.rejected>q.received OR q.rejection_pct NOT BETWEEN 0 AND 100""",
    "transfer eligibility": """SELECT capability FROM transfer_review WHERE status LIKE 'QUALIFIED%'
        AND (approval_date IS NULL OR target_certificate IS NULL OR remaining_min<=(setup_hours+tooling_hours)*60)""",
    "staff mix": """SELECT site FROM facilities f LEFT JOIN workforce USING(site)
      WHERE permanent IS NULL OR employees!=permanent+temporary OR cross_trained>employees""",
    "functional coverage": """SELECT site FROM facilities LEFT JOIN facility_resilience USING(site)
      LEFT JOIN schedules USING(site) WHERE weekly_minutes IS NULL OR weekly_minutes<=0 OR skilled_staff>employees
      OR water_days<0 OR generator_hours<0 OR backup_pct>100""",
    "route coverage": """SELECT site FROM routes WHERE mode='road estimate'
        EXCEPT SELECT site FROM facility_plant_routes""",
    "upstream events": """SELECT order_id FROM orders o JOIN disruptions d USING(event_id)
        JOIN eligibility e USING(capability) WHERE d.started>ordered_on OR cause!=event_type
        OR (cause='INPUT_SHORTAGE' AND NOT EXISTS (SELECT 1 FROM dependencies
          WHERE direct_id=e.supplier_id AND upstream_id=d.source_id AND buffer_days<d.duration_days))
        OR (cause='GRID_OUTAGE' AND NOT EXISTS (SELECT 1 FROM connections
           WHERE site=e.site AND node=d.source_id))""",
    "accounting": """SELECT supplier_id FROM financials WHERE assets<>liabilities+equity OR
        assets<current_assets OR current_liabilities>liabilities OR equity<=0 OR
        current_assets<>cash+receivables+inventory OR profit<>revenue-expenses-interest-tax""",
    "quarter coverage": "SELECT supplier_id FROM financials GROUP BY 1 HAVING count(*)!=12",
    "upstream shares": """SELECT supplier_id FROM commercial_terms LEFT JOIN dependencies
        ON supplier_id=direct_id GROUP BY 1 HAVING coalesce(sum(share_pct),0)!=100""",
    "tier roles": """SELECT direct_id FROM dependencies d JOIN suppliers s ON d.upstream_id=s.supplier_id
        JOIN suppliers b ON b.supplier_id=d.direct_id WHERE s.network_role!='Upstream candidate'
        OR b.network_role!='Direct' OR s.business_category!=d.input_category OR b.industry_sector!=s.industry_sector""",
    "production scope": """SELECT resource FROM resources JOIN facilities USING(site)
        JOIN suppliers USING(supplier_id) WHERE (kind='production')!=(machines>0)
        OR (kind='production' AND supplier_type IN ('Trader','Distributor'))""",
    "pack compatibility": """SELECT po_id FROM benchmark_links JOIN capabilities USING(capability)
        WHERE ordered%pack!=0 OR ordered<minimum_qty""",
    "commitment before dispatch": """SELECT order_id FROM commitments JOIN shipments USING(order_id)
        WHERE recorded>dispatch""",
    "negotiated discount": """SELECT order_id FROM quotes LEFT JOIN negotiations USING(order_id)
        WHERE agreed_on IS NULL OR agreed_on>issued OR negotiated_bp!=standing_bp+accepted_extra_bp""",
    "benchmark approval": """SELECT po_id FROM benchmark_links JOIN eligibility USING(capability)
        WHERE certificate IS NULL OR approved_from IS NULL OR
        order_date NOT BETWEEN max(approved_from,valid_from) AND min(approved_until,valid_to)""",
    "qualification": """SELECT order_id FROM orders JOIN eligibility USING(capability)
        JOIN capabilities c USING(capability) WHERE certificate IS NULL OR status!='ISSUED'
        OR c.approved_from IS NULL OR ordered_on NOT BETWEEN max(c.approved_from,valid_from)
        AND min(c.approved_until,valid_to) OR qty<minimum_qty OR qty%pack!=0""",
    "capacity": """WITH allocations AS (SELECT resource,substr(ordered_on,1,7) AS month,
        sum(required_minutes) AS allocated FROM orders JOIN capabilities USING(capability) GROUP BY 1,2)
        SELECT resource FROM resource_month LEFT JOIN allocations USING(resource,month)
        WHERE used_min!=coalesce(allocated,0) OR used_min>free_min OR free_min<0""",
    "production minutes": """SELECT order_id FROM orders JOIN capabilities USING(capability)
        WHERE required_minutes!=changeover_min+(qty*seconds_per_unit+59)/60""",
    "financial availability": """SELECT order_id FROM orders o JOIN eligibility USING(capability)
        LEFT JOIN financials f USING(supplier_id) WHERE f.period_end=o.signal_period AND available_on>ordered_on""",
    "pricing": """SELECT order_id FROM orders o LEFT JOIN quotes q USING(order_id)
        WHERE unit_paise IS NULL OR landed_paise!=qty*unit_paise+freight_paise
        OR unit_paise!=(list_paise*(10000-tier_bp-negotiated_bp)+5000)/10000
        OR ordered_on NOT BETWEEN issued AND expires OR tier_bp!=(SELECT max(discount_bp)
        FROM price_tiers t WHERE t.capability=o.capability AND minimum<=qty)""",
    "receipts": """SELECT order_id FROM orders o JOIN shipments s USING(order_id)
        GROUP BY order_id HAVING sum(s.qty)>o.qty OR min(dispatch)<ordered_on OR max(arrival)>'2026-12-31'
        OR min(julianday(arrival)-julianday(dispatch))<0""",
    "settlement": """SELECT order_id FROM order_results r LEFT JOIN invoices i USING(order_id)
        JOIN quotes q USING(order_id) WHERE (complete IS NULL)!=(i.issued IS NULL)
        OR i.issued!=complete OR paid>'2026-12-31' OR amount_paise!=(received-rejected)*unit_paise+freight_paise""",
    "communication": """SELECT order_id FROM orders JOIN messages USING(order_id)
        GROUP BY order_id HAVING min(sent)<ordered_on OR max(sent)>'2026-12-31' OR
        sum(kind='CONFIRM')!=1 OR sum(kind='REQUEST')!=1""",
    "commitments": """SELECT order_id FROM commitments c JOIN orders o USING(order_id)
        WHERE c.recorded<o.ordered_on OR c.recorded>c.promised OR c.quantity<>o.qty
        OR (revision=0 AND c.promised!=o.due)""",
    "sales coverage": """SELECT supplier_id FROM buyer_relationships
        WHERE three_year_spend_to_sales_pct>100 OR three_year_spend_to_sales_pct<0""",
    "monthly assignment": """SELECT order_id FROM orders JOIN capabilities USING(capability)
        LEFT JOIN resource_month m ON m.resource=capabilities.resource AND m.month=substr(ordered_on,1,7)
        WHERE m.resource IS NULL OR orders.event_id IS NOT m.event_id""",
    "published financial signals": """SELECT order_id FROM orders JOIN eligibility USING(capability)
        WHERE signal_period IS NOT (SELECT max(period_end) FROM financials f
        WHERE f.supplier_id=eligibility.supplier_id AND f.available_on<=ordered_on)""",
    "monthly coverage": """SELECT resource FROM resources LEFT JOIN resource_month USING(resource)
        GROUP BY resource HAVING count(month)!=36""",
}


def validate(db):
    facilities.validate(db)
    for (name,) in db.execute("SELECT name FROM sqlite_master WHERE type='view'"):
        db.execute(f'SELECT * FROM "{name}" LIMIT 0')
    for label, sql in CHECKS.items():
        issue = db.execute(sql + " LIMIT 1").fetchone()
        if issue:
            raise ValueError(f"{label} failed for {issue[0]}")
    for table, count in {
        "suppliers": 700,
        "financials": 8400,
        "commercial_terms": 500,
        "benchmark_links": 1500,
        "benchmark_quotes": 18989,
        "materials": 200,
    }.items():
        geography.check(
            db.execute(f"SELECT count(*) FROM {table}").fetchone()[0] == count, table
        )
    geography.check(
        db.execute("PRAGMA integrity_check").fetchone()[0] == "ok", "integrity"
    )
    geography.check(
        db.execute(
            "SELECT count(DISTINCT substr(ordered_on,1,7)) FROM orders"
        ).fetchone()[0]
        == 36,
        "Missing order month",
    )


def build():
    cases, offers = (
        supplier_master.read_rows("scenarios"),
        supplier_master.read_rows("offers"),
    )
    db = geography.build()
    supplier_master.validate(db, cases, offers)
    db.row_factory = None
    facilities.create(db, SEED)
    facilities.validate(db)
    print("2B facilities passed", flush=True)
    supplier_operations.create(db, SEED, cases, offers)
    supplier_history.simulate(db, SEED)
    db.executescript(
        (supplier_master.ROOT / "database/schema/phase2_site_metrics.sql").read_text(
            "utf8"
        )
    )
    supplier_operations.transfer_qualifications(db, SEED)
    db.execute("""CREATE VIEW benchmark_context AS
        SELECT po_id,supplier_id,material_id,plant_id,contract,version,site,city,region,
        function,ordered,deadline,'SIMULATED SITE / CITY ONLY' AS provenance
        FROM benchmark_links JOIN eligibility USING(capability) JOIN site_directory USING(site,supplier_id)""")
    db.execute(
        "CREATE TABLE dataset_info(scope TEXT, as_of TEXT, simulated TEXT, seed INTEGER)"
    )
    db.execute(
        "INSERT INTO dataset_info VALUES('PHASE 2 OFFLINE','2026-12-31','ALL BUSINESS DATA',?)",
        (SEED,),
    )
    db.commit()
    validate(db)
    return db


def report(db):
    tables = [
        r[0]
        for r in db.execute(
            "SELECT name FROM sqlite_master WHERE type='table' ORDER BY 1"
        )
    ]
    return dict(
        status="PASS",
        scope="SYNTHETIC BUSINESS DATA / REAL CITY REFERENCES",
        seed=SEED,
        checks=list(CHECKS),
        as_of="2026-12-31",
        counts={
            t: db.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in tables
        },
        eligibility=dict(
            db.execute("SELECT snapshot_status,count(*) FROM eligibility GROUP BY 1")
        ),
        order_causes=dict(db.execute("SELECT cause,count(*) FROM orders GROUP BY 1")),
        suppliers_without_orders=db.execute(
            "SELECT count(*) FROM buyer_relationships WHERE historical_orders=0"
        ).fetchone()[0],
    )


def main():
    db = build()
    result = report(db)
    geography.export(db, OUTPUT, EXPORTS, synthetic=True)
    path = OUTPUT / "synthetic_phase2.sqlite"
    # Backing up over an existing database advances SQLite's change counter.
    # A fresh destination makes the bytes stable and leaves the old file usable on failure.
    with TemporaryDirectory(dir=OUTPUT) as staging:
        staged = Path(staging) / path.name
        dest = sqlite3.connect(staged)
        try:
            db.backup(dest)
            geography.check(
                dest.execute("PRAGMA integrity_check").fetchone()[0] == "ok",
                "Saved database",
            )
        finally:
            dest.close()
        staged.replace(path)
    db.close()
    result["sha256"] = {}
    for p in [path] + [OUTPUT / (t + ".csv") for t in EXPORTS]:
        digest = hashlib.sha256()
        with p.open("rb") as stream:
            for block in iter(lambda: stream.read(1048576), b""):
                digest.update(block)
        result["sha256"][p.name] = digest.hexdigest()
    (OUTPUT / "validation.json").write_text(
        json.dumps(result, indent=2), encoding="utf8"
    )
    print("Phase 2 PASS", result["counts"])


if __name__ == "__main__":
    main()
