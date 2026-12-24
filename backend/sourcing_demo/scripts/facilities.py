"""Phase 2B.2–2B.5. Fictional sites use validated city anchors, never parcel coordinates."""

from math import asin, ceil, cos, radians, sin, sqrt
from random import Random

SCHEMA = """
CREATE TABLE facilities(site TEXT PRIMARY KEY, supplier_id TEXT REFERENCES suppliers,
 zone_id TEXT REFERENCES industrial_zones, function TEXT, tenure TEXT, opened_year INTEGER,
 employees INTEGER CHECK(employees>0), total_m2 INTEGER, production_m2 INTEGER, storage_m2 INTEGER,
 support_m2 INTEGER,CHECK(total_m2=production_m2+storage_m2+support_m2));
CREATE TABLE schedules(site TEXT PRIMARY KEY REFERENCES facilities, shifts INTEGER, shift_minutes INTEGER,
 break_minutes INTEGER, days_per_week INTEGER, maintenance_min_week INTEGER, skilled_staff INTEGER,
 CHECK(shifts*shift_minutes<=1440));
CREATE TABLE networks(node TEXT PRIMARY KEY, zone_id TEXT REFERENCES industrial_zones, kind TEXT);
CREATE TABLE connections(site TEXT REFERENCES facilities, node TEXT REFERENCES networks,
 PRIMARY KEY(site,node));
CREATE TABLE utilities(site TEXT PRIMARY KEY REFERENCES facilities, peak_kw INTEGER, critical_kw INTEGER,
 backup_kw INTEGER, fuel_l INTEGER, consumption_lph INTEGER, water_l_day INTEGER, water_reserve_l INTEGER);
CREATE TABLE warehouses(site TEXT PRIMARY KEY REFERENCES facilities, pallet_slots INTEGER,
 docks INTEGER, dispatch_pallets_day INTEGER, climate_control INTEGER);
CREATE TABLE routes(site TEXT REFERENCES facilities, plant_id TEXT REFERENCES buyer_plants,
 city_distance_km REAL, estimated_km INTEGER, transit_days INTEGER, mode TEXT,
 PRIMARY KEY(site,plant_id),CHECK(estimated_km>=city_distance_km));
CREATE TABLE hazard_profiles(zone_id TEXT REFERENCES industrial_zones, hazard TEXT, simulated_level INTEGER,
 PRIMARY KEY(zone_id,hazard));
CREATE TABLE exposure(site TEXT REFERENCES facilities, hazard TEXT, protected INTEGER, modeled_loss_pct INTEGER,
 PRIMARY KEY(site,hazard));
CREATE TABLE continuity(site TEXT PRIMARY KEY REFERENCES facilities, plan INTEGER, target_hours INTEGER,
 modeled_recovery_hours INTEGER, drill_date TEXT);
CREATE TABLE transfer_options(origin TEXT REFERENCES facilities, destination TEXT REFERENCES facilities,
 setup_hours INTEGER, review TEXT, PRIMARY KEY(origin,destination),CHECK(origin!=destination));
CREATE VIEW site_directory AS SELECT site,supplier_id,function,employees,city,region,country,timezone,
 latitude AS city_latitude,longitude AS city_longitude,'SYNTHETIC SITE / CITY ONLY' AS evidence
 FROM facilities JOIN industrial_zones USING(zone_id) JOIN cities USING(city_id)
 JOIN regions USING(region_id) JOIN countries USING(country_code);
CREATE VIEW shared_infrastructure AS SELECT node,kind,count(DISTINCT supplier_id) AS suppliers_exposed
 FROM connections JOIN networks USING(node) JOIN facilities USING(site)
 GROUP BY node HAVING count(DISTINCT supplier_id)>1;
"""


def distance(p, q):
    a, b, c, d = map(radians, (*p, *q))
    return 12742 * asin(
        sqrt(min(1, sin((a - c) / 2) ** 2 + cos(a) * cos(c) * sin((b - d) / 2) ** 2))
    )


def create(db, seed):
    db.executescript(SCHEMA)
    rng = Random(f"sites-{seed}")
    coords, zones, country = {}, {}, {}
    for (
        zid,
        cid,
        lat,
        lon,
        code,
    ) in db.execute("""SELECT zone_id,city_id,latitude,longitude,country_code
            FROM industrial_zones JOIN cities USING(city_id) JOIN regions USING(region_id) ORDER BY zone_id"""):
        coords[cid] = lat, lon
        zones.setdefault(cid, []).append(zid)
        country[cid] = code
        for kind in ("grid", "water", "freight"):
            db.execute("INSERT INTO networks VALUES(?,?,?)", (kind + zid, zid, kind))
        for hazard in ("flood", "heat", "outage", "transport"):
            db.execute(
                "INSERT INTO hazard_profiles VALUES(?,?,?)",
                (zid, hazard, rng.randint(1, 5)),
            )
    buyers = dict(db.execute("SELECT plant_id,city_id FROM buyer_plants"))
    for (
        sid,
        kind,
        n,
        year,
        hq,
    ) in db.execute("""SELECT supplier_id,supplier_type,employee_count,
        established_year,city_id FROM suppliers JOIN headquarters USING(supplier_id) ORDER BY supplier_id"""):
        maker = kind in ("Manufacturer", "Contract manufacturer")
        functions = [
            "plant" if maker else "warehouse" if kind == "Distributor" else "office"
        ]
        if n >= 60:
            functions.append(
                "office" if maker else "warehouse" if kind == "Trader" else "office"
            )
        if n >= 180 or (maker and n >= 80 and rng.random() < 0.45):
            functions.append("warehouse")
        if n >= 420:
            functions.extend(["plant" if maker else "warehouse"] * min(3, n // 420))
        weights = [
            rng.uniform(0.8, 1.2) * {"plant": 6, "warehouse": 2, "office": 1}[f]
            for f in functions
        ]
        staff = [int(n * w / sum(weights)) for w in weights]
        staff[0] += n - sum(staff)
        plants = []
        nearby = sorted(
            (cid for cid in coords if country[cid] == country[hq] and cid != hq),
            key=lambda cid: distance(coords[cid], coords[hq]),
        )
        for i, (function, people) in enumerate(zip(functions, staff, strict=True)):
            site = f"{sid}-F{i + 1}"
            cid = (
                hq
                if function == "office" or (i == 0 and rng.random() < 0.7)
                else rng.choice(nearby[:6])
            )
            zone = rng.choice(zones[cid])
            production = function == "plant"
            if production:
                plants.append(site)
            area = (
                people * rng.randint(30, 80)
                if production
                else people * (105 if function == "warehouse" else 14)
            )
            work = int(area * 0.68) if production else 0
            storage = int(
                area * (0.18 if production else 0.84 if function == "warehouse" else 0)
            )
            db.execute(
                "INSERT INTO facilities VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                (
                    site,
                    sid,
                    zone,
                    function,
                    rng.choice(["leased", "owned"]),
                    rng.randint(year, 2023),
                    people,
                    area,
                    work,
                    storage,
                    area - work - storage,
                ),
            )
            shifts = 1 if function == "office" or people < 25 else rng.choice([2, 2, 3])
            db.execute(
                "INSERT INTO schedules VALUES(?,?,?,?,?,?,?)",
                (
                    site,
                    shifts,
                    480,
                    30,
                    6 if production else 5,
                    180 if production else 0,
                    max(1, people // 3),
                ),
            )
            for kind_name in ("grid", "water", "freight"):
                db.execute(
                    "INSERT INTO connections VALUES(?,?)", (site, kind_name + zone)
                )
            peak = max(5, people * rng.randint(3, 9) if production else people * 2)
            backup = int(peak * rng.choice([0, 0.3, 0.6, 1]))
            burn = ceil(backup * 0.25)
            water = people * (250 if production else 40)
            db.execute(
                "INSERT INTO utilities VALUES(?,?,?,?,?,?,?,?)",
                (
                    site,
                    peak,
                    ceil(0.4 * peak),
                    backup,
                    burn * rng.randint(4, 48),
                    burn,
                    water,
                    water * rng.randint(1, 5),
                ),
            )
            if storage:
                docks = max(1, storage // 1000)
                db.execute(
                    "INSERT INTO warehouses VALUES(?,?,?,?,?)",
                    (site, max(1, storage // 3), docks, docks * 60, rng.randrange(2)),
                )
            for plant, end in buyers.items():
                km = distance(coords[cid], coords[end])
                local = country[cid] == "IN"
                estimate = ceil(km * 1.28 + 12) if local else ceil(km * 1.45 + 100)
                db.execute(
                    "INSERT INTO routes VALUES(?,?,?,?,?,?)",
                    (
                        site,
                        plant,
                        round(km, 3),
                        estimate,
                        ceil(estimate / 420) if local else 7 + ceil(estimate / 600),
                        "road estimate" if local else "multimodal estimate",
                    ),
                )
            plan = rng.random() < (0.85 if n > 150 else 0.45)
            db.execute(
                "INSERT INTO continuity VALUES(?,?,?,?,?)",
                (
                    site,
                    plan,
                    48 if plan else None,
                    rng.randint(12, 96) if plan else rng.randint(72, 240),
                    "2026-06-01" if plan else None,
                ),
            )
            for hazard, level in db.execute(
                "SELECT hazard,simulated_level FROM hazard_profiles WHERE zone_id=?",
                (zone,),
            ):
                protected = (
                    backup >= peak * 0.4
                    if hazard == "outage"
                    else plan and rng.random() < 0.6
                )
                db.execute(
                    "INSERT INTO exposure VALUES(?,?,?,?)",
                    (site, hazard, protected, level * (7 if protected else 16)),
                )
        for origin in plants:
            for target in plants:
                if target != origin:
                    db.execute(
                        "INSERT INTO transfer_options VALUES(?,?,?,?)",
                        (
                            origin,
                            target,
                            rng.randint(8, 72),
                            "CHECK MATERIAL, TOOLING AND CAPACITY",
                        ),
                    )


def validate(db):
    checks = {
        "headcount": """SELECT supplier_id FROM suppliers LEFT JOIN facilities USING(supplier_id)
            GROUP BY supplier_id HAVING coalesce(sum(employees),0)<>employee_count""",
        "operating scope": """SELECT supplier_id FROM suppliers JOIN facilities USING(supplier_id)
            GROUP BY supplier_id HAVING max(function='plant')<>(supplier_type IN ('Manufacturer','Contract manufacturer'))""",
        "dates": """SELECT site FROM facilities JOIN suppliers USING(supplier_id)
            WHERE opened_year<established_year OR opened_year>2023""",
        "coverage": """SELECT site FROM facilities LEFT JOIN routes USING(site) GROUP BY site HAVING count(plant_id)!=5""",
        "infrastructure": """SELECT site FROM connections JOIN networks USING(node) JOIN facilities USING(site)
            WHERE networks.zone_id!=facilities.zone_id""",
        "backup": "SELECT site FROM utilities WHERE (backup_kw=0)!=(fuel_l=0) OR backup_kw>peak_kw",
        "transfers": """SELECT origin FROM transfer_options t JOIN facilities a ON a.site=t.origin
            JOIN facilities b ON b.site=t.destination WHERE a.supplier_id!=b.supplier_id OR
            a.function!='plant' OR b.function!='plant'""",
    }
    for label, sql in checks.items():
        if db.execute(sql).fetchone():
            raise ValueError("Invalid facility " + label)
    if db.execute("PRAGMA foreign_key_check").fetchone():
        raise ValueError("Invalid facility relationship")
