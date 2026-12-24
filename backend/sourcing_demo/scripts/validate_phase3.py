"""Independent reconciliation of a Phase 3 snapshot against its Phase 2 source."""

import csv
import json
import sqlite3
from collections import Counter
from hashlib import sha256
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
OUT = ROOT / "outputs/phase3"
SOURCE = ROOT / "outputs/phase2/synthetic_phase2.sqlite"
CHECKS = {
    "forecast consumption": """SELECT f.sku FROM forecast f LEFT JOIN (SELECT sku,planned,sum(j.qty) qty
       FROM jobs j JOIN sales USING(so) GROUP BY sku,planned) o ON f.sku=o.sku AND f.week=o.planned
       WHERE f.firm<>coalesce(o.qty,0) OR remaining<>max(forecast_qty-firm,0)""",
    "independent benchmark": """SELECT po FROM benchmark_stress b LEFT JOIN old.benchmark_context o ON po=o.po_id
 WHERE po_id IS NULL OR supplier!=supplier_id OR mat!=material_id OR plant!=plant_id
 OR incremental_gap!=delayed_gap-baseline_gap OR (revised_arrival>=b.deadline AND incremental_gap<0)""",
    "PO source": """SELECT po FROM purchases p LEFT JOIN (SELECT order_id,plant_id,material_id,qty,unit_paise,supplier_id,site FROM old.orders
 JOIN old.quotes USING(order_id) JOIN old.eligibility USING(capability)) o ON p.po=o.order_id
 WHERE source='PHASE2' AND (order_id IS NULL OR p.qty<>o.qty OR p.sid<>o.supplier_id OR p.mat<>o.material_id
 OR p.site<>o.site OR p.plant<>o.plant_id OR p.paise<>unit_paise)""",
    "shipment identity": """SELECT s.order_id FROM old.shipments s LEFT JOIN lots l ON s.order_id=l.po AND s.batch=l.batch
 WHERE l.lot IS NULL OR s.qty!=l.qty OR s.arrival!=l.arrival OR s.rejected!=l.rejected""",
    "receipt conservation": """SELECT l.lot FROM lots l LEFT JOIN ledger t USING(lot) GROUP BY l.lot HAVING
 sum(CASE WHEN kind='RECEIVE' THEN t.qty ELSE 0 END)<>l.qty OR
 sum(CASE WHEN kind='REJECT' THEN t.qty ELSE 0 END)<>CASE WHEN release<='2027-06-30' THEN l.rejected ELSE 0 END OR
 sum(CASE WHEN kind='RELEASE' AND source!='TRANSIT' THEN t.qty ELSE 0 END)<>CASE WHEN release<='2027-06-30' THEN l.qty-l.rejected ELSE 0 END""",
    "stock timing": """SELECT tx FROM ledger JOIN lots USING(lot) JOIN purchases USING(po) WHERE
 ledger.mat!=purchases.mat OR day<arrival OR (kind IN ('ISSUE','TRANSFER','CONSUME') AND (day<release OR day>=expiry))""",
    "workload": """WITH slots AS (SELECT *,lag(finish_min) over(partition by day,line order by start_min,finish_min) prev FROM operations WHERE produced>0)
 SELECT job FROM slots JOIN lines USING(line) WHERE start_min<prev OR finish_min>usable_min
 OR finish_min-start_min!=15+produced*4 OR produced>planned""",
    "line routing": """SELECT job FROM jobs JOIN sales USING(so) JOIN routing USING(sku) WHERE jobs.line!=routing.line""",
    "BOM completeness": """SELECT job FROM jobs JOIN sales USING(so) JOIN bom_explosion b ON b.sku=sales.sku AND b.revision=jobs.revision
 LEFT JOIN requirements r USING(job,mat) JOIN materials m USING(mat) WHERE net IS NULL OR net!=jobs.qty*per_product
 OR m.unit!=b.unit OR planned NOT BETWEEN valid_from AND valid_to OR gross!=net+net/100""",
    "reservation": """SELECT job FROM reservations r LEFT JOIN consumption c USING(job,day,mat) WHERE r.issued!=coalesce(c.actual,0) OR issued>reserved OR reserved>requested""",
    "consumption": """SELECT job FROM consumption c JOIN operations o USING(job,day) JOIN requirements r USING(job,mat)
 JOIN jobs j USING(job) WHERE c.net!=o.produced*(r.net/j.qty) OR c.actual!=c.net+c.scrap""",
    "issue quantities": """WITH totals AS (SELECT ref job,day,mat,sum(qty) q,sum(qty*unit_paise) cost FROM ledger WHERE kind='CONSUME' GROUP BY ref,day,mat)
 SELECT job FROM consumption c LEFT JOIN totals t USING(job,day,mat) WHERE t.q IS NULL OR t.q!=actual OR c.cost!=t.cost""",
    "delivery": """SELECT job FROM operations o LEFT JOIN deliveries d USING(job,day) LEFT JOIN finished_movements f USING(job,day)
 WHERE produced!=coalesce(d.qty,0) OR produced!=coalesce(dispatched,0)""",
    "open quantities": "SELECT job FROM production_status WHERE remaining<0 OR completed<0",
    "forecast": "SELECT sku FROM forecast WHERE firm+remaining!=max(firm,forecast_qty) OR created>week",
    "shortage arithmetic": "SELECT id FROM shortages WHERE needed-available!=gap OR gap<=0",
    "protected source": "SELECT id FROM transfers WHERE prior_stock-qty<donor_floor OR dispatch>=arrival OR plant=dest",
    "transfer conservation": """WITH movements AS (SELECT ref,sum(CASE WHEN kind='TRANSFER' THEN qty ELSE 0 END) sent,
 sum(CASE WHEN source='TRANSIT' THEN qty ELSE 0 END) received FROM ledger WHERE kind='TRANSFER' OR source='TRANSIT' GROUP BY ref)
 SELECT id FROM transfers LEFT JOIN movements ON id=ref WHERE sent IS NULL OR sent!=qty OR received!=qty""",
    "capacity provenance": """SELECT po FROM replenishment r JOIN suppliers s USING(cap)
    JOIN old.resources original ON original.resource=s.resource WHERE weekly_limit!=original.daily_minutes*7/2""",
    "capacity": "SELECT resource FROM replenishment JOIN suppliers USING(cap) GROUP BY resource,decision HAVING sum(minutes)>min(weekly_limit)",
    "procurement": """SELECT po FROM replenishment r JOIN purchases p USING(po) JOIN suppliers s USING(cap)
 WHERE p.sid!=s.sid OR p.site!=s.site OR p.mat!=s.mat OR p.plant!=s.plant OR decision NOT BETWEEN approved AND expires
 OR qty<moq OR qty%pack!=0 OR position>rop OR decision<'2027-01-01'""",
    "warehouse": "SELECT plant FROM storage_load JOIN warehouses USING(plant) WHERE kind='RAW' AND (storage_load.pallets>warehouses.pallets OR kg>max_kg)",
    "inspection capacity": """SELECT day,plant FROM balances JOIN materials USING(mat) JOIN warehouses USING(plant)
 WHERE kind='HOLD' GROUP BY day,plant HAVING sum((hold+pallet_qty-1)/pallet_qty)>daily_pallets OR sum(hold*grams)>1000*max_kg""",
    "exposure": "SELECT job FROM exposure JOIN jobs USING(job) JOIN sales USING(so) JOIN products USING(sku) WHERE margin_at_risk!=delayed*(sales.price-variable_cost) OR review!=(margin_at_risk>85000000)",
    "substitution": """SELECT original FROM substitutions JOIN materials a ON a.mat=original JOIN materials b ON b.mat=alternative
 WHERE original=alternative OR a.unit!=b.unit OR a.family!=b.family OR ratio<=0""",
    "history coverage": "SELECT plant,mat FROM balances GROUP BY plant,mat HAVING count(*)!=1277",
    "plan history": "SELECT plant,mat FROM planning GROUP BY plant,mat HAVING count(*)!=42",
}
EXPORTS = {
    "demand_accuracy": "SELECT * FROM demand_accuracy",
    "benchmark_stress": "SELECT * FROM benchmark_stress",
    "shortage_episodes": "SELECT * FROM shortage_episodes",
    "service_by_period": "SELECT * FROM service_by_period",
    "inventory_kpis": "SELECT * FROM inventory_kpis",
    "plant_material": "SELECT p.*,m.name,m.unit FROM policies p JOIN materials m USING(mat)",
    "customer_service": "SELECT * FROM customer_service",
    "safety_stock": "SELECT * FROM safety_summary",
    "performance": "SELECT * FROM metrics",
    "production": "SELECT * FROM order_risk",
    "transfers": "SELECT * FROM transfers",
    "replenishment": "SELECT * FROM replenishment_performance",
    "exposure": "SELECT * FROM daily_exposure",
    "mitigation": "SELECT * FROM option_review",
    "exceptions": "SELECT * FROM exceptions",
    "material_requirements": "SELECT * FROM bom_explosion",
    "plants": "SELECT * FROM plants",
    "shortage_forecasts": "SELECT * FROM projections WHERE day>='2027-01-01'",
    "monthly_usage": "SELECT * FROM planning_metrics",
}


def require(value, detail):
    if not value:
        raise ValueError(detail)


def replay(db):
    # Reconstruct the independent physical state at each day's close from posted movements.
    raw, hold, lots = Counter(), Counter(), Counter()
    moves = iter(
        db.execute("SELECT day,lot,mat,source,dest,qty,tx FROM ledger ORDER BY tx")
    )
    row = next(moves, None)
    for day, p, m, n, h in db.execute(
        "SELECT day,plant,mat,released,hold FROM balances ORDER BY day,plant,mat"
    ):
        while row and row[0] <= day:
            when, lot, material, src, dst, qty, tx = row
            require(when == day, "Out of order transaction")
            for wh, delta in ((src, -qty), (dst, qty)):
                if wh.endswith("-RAW"):
                    raw[wh[:8], material] += delta
                if wh.endswith("-HOLD"):
                    hold[wh[:8], material] += delta
                if wh not in ("SUPPLIER", "CONSUMED", "SCRAP"):
                    lots[wh, lot] += delta
                    require(lots[wh, lot] >= 0, f"Overdraw {tx}")
            row = next(moves, None)
        require(n == raw[p, m] and h == hold[p, m], f"Ledger mismatch {day} {p} {m}")
    require(
        row is None
        and not any(
            q for (wh, _), q in lots.items() if wh == "TRANSIT" or wh.endswith("-WIP")
        ),
        "Unposted movement",
    )


def validate(db, source=SOURCE):
    db.execute("ATTACH DATABASE ? AS old", (source.as_uri() + "?mode=ro",))
    require(db.execute("PRAGMA integrity_check").fetchone()[0] == "ok", "integrity")
    require(not db.execute("PRAGMA foreign_key_check").fetchone(), "orphan")
    for (name,) in db.execute("SELECT name FROM sqlite_master WHERE type='view'"):
        db.execute(f"SELECT * FROM {name} LIMIT 0")
    for name, q in CHECKS.items():
        print(name, flush=True)
        issue = db.execute(q + " LIMIT 1").fetchone()
        require(not issue, f"{name} {issue}")
    counts = {
        t: db.execute(f"SELECT count(*) FROM {t}").fetchone()[0]
        for (t,) in db.execute(
            "SELECT name FROM sqlite_master WHERE type='table' ORDER BY 1"
        )
    }
    for table, expected in {
        "benchmark_stress": 1500,
        "plants": 5,
        "policies": 770,
        "materials": 200,
        "balances": 983290,
        "customers": 120,
    }.items():
        require(counts[table] == expected, table)
    require(
        db.execute("SELECT count(*) FROM purchases WHERE source='PHASE2'").fetchone()[0]
        == 59074,
        "Purchase count",
    )
    require(
        db.execute("SELECT count(*) FROM lots WHERE po LIKE 'HIST-%'").fetchone()[0]
        == 68374,
        "Batch count",
    )
    replay(db)
    return dict(
        status="PASS",
        label="SYNTHETIC",
        counts=counts,
        checks=list(CHECKS),
        replayed_rows=counts["balances"],
        exceptions=dict(db.execute("SELECT kind,count(*) FROM exceptions GROUP BY 1")),
        history=db.execute(
            "SELECT history,simulation,source_sha256,seed FROM metadata"
        ).fetchone(),
    )


def publish(path, folder):
    db = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)
    try:
        report = validate(db)
        report["sha256"] = {}

        def checksum(filename):
            h = sha256()
            with filename.open("rb") as handle:
                for block in iter(lambda: handle.read(2**20), b""):
                    h.update(block)
            return h.hexdigest()

        require(checksum(SOURCE) == report["history"][2], "Phase 2 changed")
        report["database_sha256"] = checksum(path)
        for name, q in EXPORTS.items():
            dest = folder / (name + ".csv")
            rows = db.execute(q + " ORDER BY 1,2,3")
            with dest.open("w", encoding="utf-8-sig", newline="") as f:
                writer = csv.writer(f)
                writer.writerow(["source_label"] + [c[0] for c in rows.description])
                writer.writerows(("SYNTHETIC", *r) for r in rows)
            report["sha256"][name] = sha256(dest.read_bytes()).hexdigest()
        (folder / "validation.json").write_text(
            json.dumps(report, indent=2), encoding="utf8"
        )
        print("Phase 3 validation passed", report["counts"], flush=True)
    finally:
        db.close()


if __name__ == "__main__":
    publish(OUT / "synthetic_phase3.sqlite", OUT)
