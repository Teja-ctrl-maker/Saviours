"""Build an isolated synthetic supplier history from SupplyGuard scenario inputs."""
import csv
from datetime import date, timedelta
import json
from pathlib import Path
from random import Random
import sqlite3

if __package__:
    from .select_alternate_supplier import DATA, rejection_reasons
else:
    from select_alternate_supplier import DATA, rejection_reasons

ROOT = Path(__file__).resolve().parents[3]
OUTPUT = ROOT / "outputs" / "supplier_pilot"
SEED = 4207

SCHEMA = """
PRAGMA foreign_keys=ON;
CREATE TABLE suppliers(supplier_id TEXT PRIMARY KEY, name TEXT NOT NULL);
CREATE TABLE materials(material_id TEXT PRIMARY KEY, name TEXT, unit TEXT);
CREATE TABLE relationships(
 id INTEGER PRIMARY KEY, supplier_id TEXT REFERENCES suppliers,
 material_id TEXT REFERENCES materials, plant_id TEXT, qualified_from TEXT,
 qualified_until TEXT, UNIQUE(supplier_id,material_id,plant_id));
CREATE TABLE scenarios(
 scenario_id TEXT PRIMARY KEY, po_id TEXT UNIQUE, incumbent INTEGER REFERENCES relationships,
 contract_id TEXT, agreement_version TEXT, order_date TEXT, decision TEXT, deadline TEXT,
 ordered INTEGER, received INTEGER, needed INTEGER CHECK(needed>0 AND needed+received=ordered));
CREATE TABLE history(
 line_id INTEGER PRIMARY KEY, relationship INTEGER REFERENCES relationships,
 ordered_on TEXT, due TEXT, units INTEGER CHECK(units>0));
CREATE TABLE receipts(
 line_id INTEGER REFERENCES history, batch INTEGER, arrived TEXT,
 units INTEGER CHECK(units>0), rejected INTEGER CHECK(rejected BETWEEN 0 AND units),
 PRIMARY KEY(line_id,batch));
CREATE TABLE offers(
 scenario_id TEXT REFERENCES scenarios, quote_id TEXT, relationship INTEGER REFERENCES relationships,
 observed TEXT, valid_until TEXT, hold_until TEXT, service TEXT, available INTEGER,
 confirmed INTEGER CHECK(confirmed BETWEEN 0 AND available), arrival TEXT,
 unit_paise INTEGER, freight_paise INTEGER, exclusions TEXT,
 PRIMARY KEY(scenario_id,quote_id));
CREATE INDEX history_lookup ON history(relationship,due);
CREATE VIEW comparisons AS
WITH pairs AS (
 SELECT scenario_id,incumbent AS relationship FROM scenarios
 UNION SELECT scenario_id,relationship FROM offers o JOIN scenarios s USING(scenario_id)
 WHERE o.observed<=s.decision
), lines AS (
 SELECT p.scenario_id,p.relationship,h.line_id,h.units,
 SUM(CASE WHEN b.arrived<=h.due THEN b.units ELSE 0 END)>=h.units AS otif,
 SUM(b.units) AS inspected,SUM(b.rejected) AS rejected
 FROM pairs p JOIN scenarios s USING(scenario_id)
 JOIN history h ON h.relationship=p.relationship AND h.due BETWEEN date(s.decision,'-365 days') AND s.decision
 LEFT JOIN receipts b ON b.line_id=h.line_id AND b.arrived<=s.decision
 GROUP BY p.scenario_id,p.relationship,h.line_id
), metrics AS (
 SELECT scenario_id,relationship,count(*) AS due_lines,sum(otif) AS on_time_full,
 sum(inspected) AS inspected,sum(rejected) AS rejected FROM lines GROUP BY scenario_id,relationship
), ranked AS (
 SELECT o.*,s.needed*unit_paise+freight_paise AS cost,
 row_number() OVER (PARTITION BY scenario_id,relationship ORDER BY
 s.needed*unit_paise+freight_paise,arrival,quote_id) AS priority
 FROM offers o JOIN scenarios s USING(scenario_id) WHERE exclusions=''
)
SELECT 'SYNTHETIC' AS evidence,s.po_id,s.decision,s.deadline,s.needed,
 r.supplier_id,v.name,r.material_id,r.plant_id,r.id AS relationship,
 CASE WHEN p.relationship=s.incumbent THEN 'INCUMBENT'
 WHEN q.quote_id IS NULL THEN 'NO_ELIGIBLE_SINGLE_QUOTE' ELSE 'ALTERNATE' END AS role,
 CASE WHEN r.qualified_from<=s.decision THEN r.qualified_from END AS qualified_from,
 CASE WHEN r.qualified_from<=s.decision THEN r.qualified_until END AS qualified_until,
 coalesce(m.due_lines,0) AS due_lines,m.on_time_full,
 round(100.0*m.on_time_full/m.due_lines,2) AS otif_pct,
 m.inspected,m.rejected,round(100.0*m.rejected/m.inspected,3) AS reject_pct,
 q.quote_id,q.confirmed,q.arrival,q.cost AS landed_paise
FROM pairs p JOIN scenarios s USING(scenario_id)
JOIN relationships r ON r.id=p.relationship JOIN suppliers v USING(supplier_id)
LEFT JOIN metrics m USING(scenario_id,relationship)
LEFT JOIN ranked q ON q.scenario_id=p.scenario_id AND q.relationship=p.relationship AND q.priority=1;
"""


def read_rows(name):
    with (DATA / (name + ".jsonl")).open(encoding="utf8") as source:
        return [json.loads(line) for line in source]


def generate_history(db, keys, seed, commitments):
    """Shared supplier tendencies and month shocks correlate otherwise distinct lanes."""
    relations = {}
    for rid, key in enumerate(sorted(keys), 1):
        supplier, material, plant = key
        rng = Random(f"{seed}/{supplier}/{material}/{plant}")
        reliability = Random(f"{seed}/{supplier}").uniform(.72, .99)
        defects = Random(f"{seed}/{supplier}/{material}").uniform(.001, .035)
        transit = rng.randint(2, 9)
        start = date(2025, 1, 1) + timedelta(days=rng.randrange(600))
        end = start + timedelta(days=rng.choice([365, 730, 1095]))
        if key in commitments:
            start = min(start, min(commitments[key]))
            end = max(end, max(commitments[key]))
        elif rng.random() < .06:
            start = end = None
        bounds = (str(start), str(end)) if start else (None, None)
        db.execute("INSERT INTO relationships VALUES(?,?,?,?,?,?)", (rid, *key, *bounds))
        relations[key] = (rid, *bounds)
        if not start:
            continue
        cadence = rng.choice([21, 35, 60, 90])
        volume = rng.choice([100, 250, 500, 1000])
        day = start + timedelta(days=rng.randrange(cadence))
        while day <= min(end, date(2026, 12, 28)):
            lead = transit + rng.randint(5, 14)
            due = day + timedelta(days=lead)
            units = rng.randint(volume // 2, volume * 2)
            line = db.execute("INSERT INTO history(relationship,ordered_on,due,units) VALUES(?,?,?,?)",
                              (rid, day.isoformat(), due.isoformat(), units)).lastrowid
            shock = Random(f"{seed}/{supplier}/{day:%Y-%m}").random() < .09
            delay = rng.randint(2, 10) if shock or rng.random() > reliability else rng.randint(-2, 0)
            split = rng.random() < (.55 if shock else .18)
            first = rng.randint(1, units - 1) if split else units
            for batch, amount in enumerate([first, units-first] if split else [units], 1):
                arrival = due + timedelta(days=delay + (rng.randint(1, 6) if batch == 2 else 0))
                rejected = min(amount, round(amount * defects * rng.uniform(.3, 1.7) * (2 if shock else 1)))
                db.execute("INSERT INTO receipts VALUES(?,?,?,?,?)",
                           (line, batch, arrival.isoformat(), amount, rejected))
            day += timedelta(days=cadence + rng.randint(-5, 5))
    return relations


def build(db, seed=SEED):
    cases = read_rows("scenarios")
    offers = read_rows("offers")
    db.executescript(SCHEMA)
    names, materials, keys = set(), set(), set()
    by_id = {c["scenario_id"]: c for c in cases}
    for c in cases:
        names.add((c["incumbent_supplier_id"], c["incumbent_company_name"]))
        materials.add((c["material_id"], c["material_name"], c["unit"]))
        keys.add((c["incumbent_supplier_id"], c["material_id"], c["plant_id"]))
    for o in offers:
        names.add((o["supplier_id"], o["company_name"]))
        keys.add((o["supplier_id"], o["material_id"], o["plant_id"]))
    db.executemany("INSERT INTO suppliers VALUES(?,?)", sorted(names))
    db.executemany("INSERT INTO materials VALUES(?,?,?)", sorted(materials))
    commitments = {}
    for c in cases:
        key = c["incumbent_supplier_id"], c["material_id"], c["plant_id"]
        commitments.setdefault(key, []).extend([date.fromisoformat(c["order_date"]),
                                                date.fromisoformat(c["delivery_deadline"])])
    relations = generate_history(db, keys, seed, commitments)
    for c in cases:
        rid = relations[c["incumbent_supplier_id"], c["material_id"], c["plant_id"]][0]
        db.execute("INSERT INTO scenarios VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                   (c["scenario_id"], c["po_id"], rid, c["contract_id"], c["agreement_version"], c["order_date"],
                    c["as_of_ist"], c["delivery_deadline"], c["ordered_units"],
                    c["simulated_received_units"], c["units_to_source"]))
    for o in offers:
        c = by_id[o["scenario_id"]]
        rid, start, end = relations[o["supplier_id"], o["material_id"], o["plant_id"]]
        reasons = rejection_reasons(c, o)
        if not start:
            reasons.append("UNKNOWN_QUALIFICATION")
        elif not start <= c["as_of_ist"] <= end:
            reasons.append("OUTSIDE_QUALIFICATION")
        if o["confirmed_units"] < c["units_to_source"]:
            reasons.append("INSUFFICIENT_SINGLE_QUOTE")
        db.execute("INSERT INTO offers VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                   (o["scenario_id"], o["quote_id"], rid, o["observed_on"], o["source_quote_valid_until"],
                    o["hold_valid_until"], o["service_status"], o["source_available_qty"],
                    o["confirmed_units"], o["promised_arrival"], o["unit_price_paise"],
                    o["fixed_freight_paise"], "|".join(reasons)))
    db.commit()


def main():
    OUTPUT.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(":memory:")
    build(db)
    with sqlite3.connect(OUTPUT / "synthetic.sqlite") as file:
        db.backup(file)
    with (OUTPUT / "synthetic_comparisons.csv").open("w", newline="", encoding="utf8") as dest:
        rows = db.execute("SELECT * FROM comparisons ORDER BY po_id,role,landed_paise,supplier_id")
        writer = csv.writer(dest)
        writer.writerow([col[0] for col in rows.description])
        writer.writerows(rows)
    for table in ("suppliers", "materials", "relationships", "history", "receipts", "offers", "scenarios"):
        print(table, db.execute(f"SELECT count(*) FROM {table}").fetchone()[0])
    db.close()


if __name__ == "__main__":
    main()
