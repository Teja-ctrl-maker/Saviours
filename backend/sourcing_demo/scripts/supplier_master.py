"""Phase 2A. Build an offline synthetic supplier directory and ownership register."""
import csv
from collections import Counter, defaultdict
from datetime import date, timedelta
import hashlib
import json
from random import Random
import sqlite3

if __package__:
    from .supplier_pilot import ROOT, read_rows
else:
    from supplier_pilot import ROOT, read_rows

OUTPUT = ROOT / "outputs" / "supplier_master"
AS_OF = date(2026, 12, 31)
SEED = 4207
SOURCE = "SYNTHETIC"
# Category labels describe commercial focus, not verified production capabilities.
FOCUS = {
    "Industrial bearing": ("Motion systems", "Bearing and motion components"),
    "Gear assembly": ("Motion systems", "Gears and transmission"),
    "Electric motor": ("Electrical systems", "Electric drives"),
    "Electrical cable": ("Electrical systems", "Power cable and wiring"),
    "Industrial sensor": ("Electrical systems", "Industrial instrumentation"),
    "Steel sheet": ("Metals", "Rolled steel products"),
    "Industrial fastener": ("Metals", "Fastening systems"),
    "Industrial valve": ("Fluid systems", "Flow control products"),
}
INPUTS = {
    "Motion systems": ["Forged rings", "Gear blanks", "Heat treatment"],
    "Electrical systems": ["Copper wire", "Sensor substrates", "Electrical laminations"],
    "Metals": ["Steel billets", "Alloy rod", "Surface coatings"],
    "Fluid systems": ["Valve castings", "Elastomer seals", "Precision tubing"],
}
LOCATIONS = {
    "India": ("INR", "Private Limited", ["Pune|Maharashtra", "Nashik|Maharashtra",
        "Chennai|Tamil Nadu", "Coimbatore|Tamil Nadu", "Ahmedabad|Gujarat",
        "Vadodara|Gujarat", "Bengaluru|Karnataka", "Faridabad|Haryana",
        "Hyderabad|Telangana", "Jamshedpur|Jharkhand", "Indore|Madhya Pradesh"]),
    "Germany": ("EUR", "GmbH", ["Stuttgart|Baden-Württemberg", "Augsburg|Bavaria"]),
    "Japan": ("JPY", "KK", ["Nagoya|Aichi", "Osaka|Osaka"]),
    "Malaysia": ("MYR", "Sdn Bhd", ["George Town|Penang", "Shah Alam|Selangor"]),
    "United States": ("USD", "LLC", ["Detroit|Michigan", "Cleveland|Ohio"]),
}
# Median headcounts and simulation bands are design assumptions.
PROFILES = {
    "Established manufacturer": ("Manufacturer", 1250, 15, 60),
    "Precision specialist": ("Manufacturer", 230, 6, 40),
    "Volume producer": ("Manufacturer", 660, 8, 45),
    "Small specialist": ("Manufacturer", 42, 4, 25),
    "Regional distributor": ("Distributor", 67, 4, 35),
    "Contract producer": ("Contract manufacturer", 320, 5, 35),
    "Industrial trader": ("Trader", 22, 4, 25),
}
STEMS = "Arven Belmar Crestin Devran Elvar Fenton Galven Helion Indaro Jorvik Kestran Lumen Merion Nortan Orven Prava Quorin Rivon Solven Torin Ulven Vardhan Westor Yuvan Zenro".split()
ENDS = "a ax en is or um an ia ero ix on".split()
DESCRIPTORS = {
    "Motion systems": ["Motion Works", "Drive Systems", "Mechanical Products"],
    "Electrical systems": ["Electro Systems", "Industrial Controls", "Power Systems"],
    "Metals": ["Metal Products", "Industrial Metals", "Metalworks"],
    "Fluid systems": ["Flow Systems", "Fluid Components", "Process Products"],
}


def evidence(cases, offers):
    names, categories = {}, defaultdict(Counter)
    index = {c["scenario_id"]: c for c in cases}

    def record(sid, name, case, kind):
        if names.setdefault(sid, name) != name:
            raise ValueError(f"Inconsistent source name for {sid}")
        family = case["material_name"].rsplit(" ", 1)[0]
        if family not in FOCUS:
            raise ValueError(f"Unmapped material family {family}")
        categories[sid, family][kind] += 1

    for c in cases:
        record(c["incumbent_supplier_id"], c["incumbent_company_name"], c, "orders")
    for o in offers:
        c = index[o["scenario_id"]]
        if (c["material_id"], c["plant_id"]) != (o["material_id"], o["plant_id"]):
            raise ValueError(f"Offer scope mismatch {o['quote_id']}")
        record(o["supplier_id"], o["company_name"], c, "quotes")
    return names, categories


def headcount_band(n):
    return "Small" if n < 100 else "Medium" if n < 1000 else "Large"


def generate(cases, offers, seed=SEED):
    names, counts = evidence(cases, offers)
    families = defaultdict(list)
    observations = []
    for (sid, family), n in sorted(counts.items()):
        families[sid].append((n["orders"], n["quotes"], family))
        observations.append((sid, family, n["orders"], n["quotes"], SOURCE))
    sectors = {sid: FOCUS[max(rows)[2]] for sid, rows in families.items()}
    rng = Random(seed)
    for i in range(1, 201):
        sector = rng.choice(sorted(INPUTS))
        sectors[f"UP-{i:04}"] = sector, rng.choice(INPUTS[sector])

    # Cluster subsidiaries by industry. A parent may own direct and upstream firms.
    pools = defaultdict(list)
    for sid, (sector, _) in sorted(sectors.items()):
        pools[sector].append(sid)
    for pool in pools.values():
        rng.shuffle(pool)
    parents, groups, used = {}, [], set()

    def brand(suffix):
        while True:
            name = rng.choice(STEMS) + rng.choice(ENDS) + " " + suffix
            if name not in used:
                used.add(name)
                return name

    for i in range(1, 76):
        sector = rng.choices(sorted(pools), weights=[max(0, len(pools[k])-4) for k in sorted(pools)])[0]
        gid = f"GRP-{i:04}"
        parent = brand("Industrial Holdings")
        groups.append((gid, parent, sector, AS_OF.isoformat(), SOURCE))
        for _ in range(rng.choice([2, 2, 3, 3, 4, 5])):
            parents[pools[sector].pop()] = gid

    suppliers = []
    for sid, (sector, category) in sorted(sectors.items()):
        direct = sid in names
        group = parents.get(sid)
        country = "India" if direct else rng.choices(list(LOCATIONS), [65, 12, 10, 8, 5])[0]
        currency, form, locations = LOCATIONS[country]
        city, state = rng.choice(locations).split("|")
        weights = [24, 18, 23, 6, 10, 17, 2] if group else [8, 18, 14, 20, 19, 14, 7]
        if category in ("Heat treatment", "Surface coatings"):
            weights = [0, 0, 0, 0, 0, 1, 0]
        profile = rng.choices(list(PROFILES), weights)[0]
        kind, typical, low, high = PROFILES[profile]
        age = rng.randint(low, high)
        year = AS_OF.year - age
        employees = max(5, round(rng.lognormvariate(0, .51) * typical * (1.18 if group else 1)))
        if profile == "Small specialist":
            employees = min(employees, 99)
        descriptor = {"Distributor": "Industrial Distribution", "Trader": "Industrial Trading"}.get(
            kind, rng.choice(DESCRIPTORS[sector]))
        trade = brand(descriptor)
        # Date bound precedes the earliest Phase 1 simulated history.
        onboard = None
        if direct:
            earliest = date(max(year + 1, 2005), 1, 1)
            onboard = earliest + timedelta(days=rng.randint(0, (date(2024, 12, 31)-earliest).days))
        verified = AS_OF - timedelta(days=rng.randint(0, 180)) if direct or rng.random() < .65 else None
        suppliers.append((sid, names.get(sid), trade + " " + form, trade,
            "Direct" if direct else "Upstream candidate", kind, sector, category, profile, form,
            group, year, employees, headcount_band(employees), country, state, city, currency,
            "SYN-REG-" + sid, onboard.isoformat() if onboard else None,
            "Active" if direct else "Unassessed", verified.isoformat() if verified else None,
            AS_OF.isoformat(), SOURCE))
    return {"corporate_groups": groups, "suppliers": suppliers, "category_evidence": observations}


SCHEMA = """
PRAGMA foreign_keys=ON;
CREATE TABLE corporate_groups(
 group_id TEXT PRIMARY KEY, group_name TEXT UNIQUE, industry_sector TEXT,
 as_of TEXT, record_source TEXT, UNIQUE(group_id,industry_sector));
CREATE TABLE suppliers(
 supplier_id TEXT PRIMARY KEY, legacy_name TEXT UNIQUE, legal_name TEXT UNIQUE,
 trade_name TEXT UNIQUE, network_role TEXT, supplier_type TEXT, industry_sector TEXT,
 business_category TEXT, archetype TEXT, ownership_type TEXT, parent_company_id TEXT,
 established_year INTEGER, employee_count INTEGER CHECK(employee_count>0), company_size TEXT,
 headquarters_country TEXT, headquarters_state TEXT, headquarters_city TEXT, base_currency TEXT,
 registration_id TEXT UNIQUE, onboarding_date TEXT, supplier_status TEXT, last_verified_date TEXT,
 as_of TEXT, record_source TEXT CHECK(record_source='SYNTHETIC'),
 FOREIGN KEY(parent_company_id,industry_sector) REFERENCES corporate_groups(group_id,industry_sector),
 CHECK(last_verified_date IS NULL OR last_verified_date<=as_of),
 CHECK((network_role='Direct' AND onboarding_date IS NOT NULL AND legacy_name IS NOT NULL
 AND onboarding_date<=last_verified_date AND supplier_status='Active') OR
 (network_role='Upstream candidate' AND onboarding_date IS NULL AND legacy_name IS NULL
 AND supplier_status='Unassessed')));
CREATE TABLE category_evidence(
 supplier_id TEXT REFERENCES suppliers, material_family TEXT, order_count INTEGER,
 quote_count INTEGER, record_source TEXT, PRIMARY KEY(supplier_id,material_family));
CREATE VIEW common_ownership AS
 SELECT a.supplier_id AS supplier_a,b.supplier_id AS supplier_b,g.group_id,g.group_name,
 a.network_role AS role_a,b.network_role AS role_b,g.record_source
 FROM suppliers a JOIN suppliers b ON a.parent_company_id=b.parent_company_id
 AND a.supplier_id<b.supplier_id JOIN corporate_groups g ON g.group_id=a.parent_company_id;
"""


def build(data):
    db = sqlite3.connect(":memory:")
    db.executescript(SCHEMA)
    for table, rows in data.items():
        marks = ",".join("?" for _ in rows[0])
        db.executemany(f"INSERT INTO {table} VALUES({marks})", rows)
    db.commit()
    return db


def validate(db, cases, offers):
    def require(condition, message):
        if not condition:
            raise ValueError(message)

    require(db.execute("PRAGMA integrity_check").fetchone()[0] == "ok", "SQLite integrity")
    require(not db.execute("PRAGMA foreign_key_check").fetchall(), "Orphan relationship")
    db.row_factory = sqlite3.Row
    suppliers = {r["supplier_id"]: r for r in db.execute("SELECT * FROM suppliers")}
    names, counts = evidence(cases, offers)
    require(len(names) == 500 and len(suppliers) == 700, "Supplier population")
    require({k: r["legacy_name"] for k, r in suppliers.items() if r["network_role"] == "Direct"}
            == names, "Direct supplier crosswalk")
    actual = {(r[0], r[1]): (r[2], r[3]) for r in db.execute("SELECT * FROM category_evidence")}
    require(actual == {k: (v["orders"], v["quotes"]) for k, v in counts.items()}, "Evidence reconciliation")
    for c in cases:
        require(suppliers[c["incumbent_supplier_id"]]["onboarding_date"] <= c["order_date"], "PO before onboarding")
    for o in offers:
        require(suppliers[o["supplier_id"]]["onboarding_date"] <= o["observed_on"], "Offer before onboarding")
    for sid, r in suppliers.items():
        currency, form, cities = LOCATIONS[r["headquarters_country"]]
        require(r["base_currency"] == currency and r["ownership_type"] == form and
                r["headquarters_city"] + "|" + r["headquarters_state"] in cities, sid + " geography")
        require(r["company_size"] == headcount_band(r["employee_count"]) and
                r["supplier_type"] == PROFILES[r["archetype"]][0], sid + " profile")
        require(r["record_source"] == SOURCE and r["as_of"] == AS_OF.isoformat(), sid + " provenance")
        if sid in names:
            require(r["established_year"] < int(r["onboarding_date"][:4]) and
                    r["onboarding_date"] <= "2024-12-31" and r["last_verified_date"], sid + " timeline")
            require(any((sid, f) in actual and FOCUS[f] == (r["industry_sector"], r["business_category"])
                        for f in FOCUS), sid + " unsupported focus")
        else:
            require(sid.startswith("UP-") and r["business_category"] in INPUTS[r["industry_sector"]], sid + " input")
    sizes = [r[0] for r in db.execute("""SELECT count(supplier_id) FROM corporate_groups
        LEFT JOIN suppliers ON group_id=parent_company_id GROUP BY group_id""")]
    require(len(sizes) == 75 and all(2 <= n <= 5 for n in sizes), "Group membership")
    pairs = db.execute("SELECT count(*) FROM common_ownership WHERE role_a=role_b AND role_a='Direct'").fetchone()[0]
    # Snapshot overlap only. Neither historical ownership nor quote eligibility is inferred.
    quoted = defaultdict(set)
    for o in offers:
        gid = suppliers[o["supplier_id"]]["parent_company_id"]
        if gid and o["service_status"] == "CONFIRMED":
            quoted[o["scenario_id"], gid].add(o["supplier_id"])
    overlap = sorted({scenario for (scenario, _), ids in quoted.items() if len(ids) > 1})
    return dict(source=SOURCE, as_of=str(AS_OF), validation="PASS",
                scenarios_with_common_parent_in_confirmed_service_rows=overlap,
                matched_orders=len(cases), matched_quotes=len(offers), groups=len(sizes),
                subsidiaries=sum(sizes), independent=len(suppliers)-sum(sizes), direct_sibling_pairs=pairs,
                distributions={k: dict(Counter(r[k] for r in suppliers.values())) for k in
                ("network_role", "headquarters_country", "supplier_type", "company_size", "archetype")})


def main():
    cases, offers = read_rows("scenarios"), read_rows("offers")
    data = generate(cases, offers)
    db = build(data)
    report = validate(db, cases, offers)
    report["seed"] = SEED
    OUTPUT.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(OUTPUT / "synthetic_master.sqlite") as dest:
        db.backup(dest)
    dest.close()
    for table in [*data, "common_ownership"]:
        rows = db.execute(f"SELECT * FROM {table} ORDER BY 1,2")
        path = OUTPUT / (table + ".csv")
        with path.open("w", newline="", encoding="utf-8-sig") as stream:
            writer = csv.writer(stream)
            writer.writerow([col[0] for col in rows.description])
            writer.writerows(rows)
        report.setdefault("sha256", {})[path.name] = hashlib.sha256(path.read_bytes()).hexdigest()
    db.close()
    (OUTPUT / "validation.json").write_text(json.dumps(report, indent=2), encoding="utf8")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
