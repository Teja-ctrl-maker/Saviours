"""Build the real geographic reference and explicitly simulated location assignments."""

import csv
from hashlib import sha256
import json
import sqlite3
from urllib.request import urlopen
import io
from zipfile import ZipFile
from zoneinfo import ZoneInfo

if __package__:
    from . import supplier_master as master
else:
    import supplier_master as master

OUT = master.ROOT / "outputs/geography"
CACHE = OUT / "sources"
BOUNDARY = "states.zip"
URLS = {
    n: "https://download.geonames.org/export/dump/" + n
    for n in ["cities15000.zip", "countryInfo.txt", "admin1CodesASCII.txt"]
}
URLS[BOUNDARY] = (
    "https://naturalearth.s3.amazonaws.com/10m_cultural/ne_10m_admin_1_states_provinces.zip"
)
# GeoNames IDs. Buyer city assignments are scenario assumptions only.
PLANTS = dict(
    zip(
        ["PLANT-01", "PLANT-02", "PLANT-03", "PLANT-04", "PLANT-05"],
        [1274914, 1255630, 1257486, 9915464, 7279595],
    )
)
EXTRA = [
    1253102,
    1255364,
    1258847,
    1259652,
    1264728,
    1269934,
    1270642,
    1272175,
    1273874,
    1275004,
    1275339,
    7279746,
    7279747,
]
CITIES = [
    2825297,
    2954172,
    1253573,
    1259229,
    1261731,
    1264527,
    1269300,
    1269743,
    1269843,
    1271951,
    1273865,
    1277333,
    1279233,
    1853909,
    1856057,
    1732903,
    1735106,
    4990729,
    5150529,
]
ISO = dict(
    zip(
        "DE.01 DE.02 IN.09 IN.16 IN.25 IN.38 IN.35 IN.40 IN.10 IN.19 JP.32 JP.01 MY.12 MY.09 US.MI US.OH IN.02 IN.23 IN.28 IN.13 IN.36 IN.24".split(),
        "DE-BW DE-BY IN-GJ IN-MH IN-TN IN-JH IN-MP IN-TG IN-HR IN-KA JP-27 JP-23 MY-10 MY-07 US-MI US-OH IN-AP IN-PB IN-WB IN-KL IN-UP IN-RJ".split(),
        strict=True,
    )
)


def check(ok, detail):
    if not ok:
        raise ValueError(detail)


def sources():
    CACHE.mkdir(parents=True, exist_ok=True)
    provenance = {}
    for filename, url in URLS.items():
        path = CACHE / filename
        if not path.exists():
            with urlopen(url, timeout=180) as response:
                data = response.read()
            if filename.endswith(".zip"):
                with ZipFile(io.BytesIO(data)) as archive:
                    check(archive.testzip() is None, "Corrupt archive " + filename)
            else:
                check(b"\t" in data, "Invalid lookup " + filename)
            path.write_bytes(data)
        provenance[filename] = dict(
            url=url, sha256=sha256(path.read_bytes()).hexdigest()
        )
    return provenance


def in_ring(x, y, ring):
    """Ray crossing in GeoJSON lon,lat order. Selected regions do not cross 180 degrees."""
    inside = False
    a, b = ring[-1][:2]
    for point in ring:
        c, d = point[:2]
        if (b > y) != (d > y) and x < (c - a) * (y - b) / (d - b) + a:
            inside = not inside
        a, b = c, d
    return inside


def contains(geometry, lon, lat):
    polygons = geometry["coordinates"]
    if geometry["type"] == "Polygon":
        polygons = [polygons]
    return any(
        in_ring(lon, lat, rings[0]) and not any(in_ring(lon, lat, h) for h in rings[1:])
        for rings in polygons
    )


def export(db, folder, tables, synthetic=False):
    folder.mkdir(parents=True, exist_ok=True)
    for table in tables:
        extra = ", 'SYNTHETIC BUSINESS DATA' AS simulation_label" if synthetic else ""
        result = db.execute(f"SELECT *{extra} FROM {table} ORDER BY 1,2")
        with (folder / (table + ".csv")).open(
            "w", newline="", encoding="utf-8-sig"
        ) as stream:
            writer = csv.writer(stream)
            writer.writerow([c[0] for c in result.description])
            writer.writerows(result)


def reference(db):
    provenance = sources()
    country = {
        f[0]: f[4]
        for line in (CACHE / "countryInfo.txt").read_text("utf8").splitlines()
        if line and not line.startswith("#")
        for f in [line.split("\t")]
    }
    region = {
        f[0]: f[1]
        for f in (
            line.split("\t")
            for line in (CACHE / "admin1CodesASCII.txt").read_text("utf8").splitlines()
        )
    }
    region["DE.01"] = "Baden-Württemberg"
    import shapefile

    with shapefile.Reader(str(CACHE / BOUNDARY)) as reader:
        polygons = {
            r["iso_3166_2"]: {
                "properties": r,
                "geometry": reader.shape(r.oid).__geo_interface__,
            }
            for r in reader.iterRecords()
            if r["iso_3166_2"] in ISO.values()
        }
    db.executescript("""
    CREATE TABLE countries(country_code TEXT PRIMARY KEY, country TEXT UNIQUE);
    CREATE TABLE regions(region_id TEXT PRIMARY KEY, country_code TEXT REFERENCES countries,
                         region TEXT, boundary_code TEXT UNIQUE);
    CREATE TABLE cities(city_id INTEGER PRIMARY KEY, city TEXT, region_id TEXT REFERENCES regions,
        latitude REAL CHECK(latitude BETWEEN -90 AND 90), longitude REAL CHECK(longitude BETWEEN -180 AND 180),
        timezone TEXT, source_date TEXT, source TEXT);
    CREATE TABLE headquarters(supplier_id TEXT PRIMARY KEY REFERENCES suppliers,city_id INTEGER REFERENCES cities,
        assignment TEXT);
    CREATE TABLE industrial_zones(zone_id TEXT PRIMARY KEY,city_id INTEGER REFERENCES cities,
        zone_name TEXT,source TEXT);
    CREATE TABLE buyer_plants(plant_id TEXT PRIMARY KEY,city_id INTEGER REFERENCES cities,assignment TEXT);
    """)
    ids = set(CITIES + EXTRA + list(PLANTS.values()))
    with ZipFile(CACHE / "cities15000.zip") as archive:
        rows = [
            line.decode().rstrip("\r\n").split("\t")
            for line in archive.open("cities15000.txt")
            if int(line.split(b"\t", 1)[0]) in ids
        ]
    check(len(rows) == len(ids), "Missing GeoNames city")
    for f in rows:
        code, rid = f[8], f[8] + "." + f[10]
        iso = ISO[rid]
        feature = polygons.get(iso)
        check(
            feature and feature["properties"]["iso_a2"] == code,
            "Missing boundary " + iso,
        )
        lat, lon = float(f[4]), float(f[5])
        check(
            contains(feature["geometry"], lon, lat),
            f"Outside {iso}: {f[2]} ({lat},{lon})",
        )
        expected_zones = {
            "IN": "Asia/Kolkata",
            "JP": "Asia/Tokyo",
            "MY": "Asia/Kuala_Lumpur",
            "DE": "Europe/Berlin",
            "US": "America/Detroit" if rid == "US.MI" else "America/New_York",
        }
        check(ZoneInfo(f[17]).key == expected_zones[code], "Timezone mismatch " + f[2])
        db.execute("INSERT OR IGNORE INTO countries VALUES(?,?)", (code, country[code]))
        db.execute(
            "INSERT OR IGNORE INTO regions VALUES(?,?,?,?)",
            (rid, code, region[rid], iso),
        )
        db.execute(
            "INSERT INTO cities VALUES(?,?,?,?,?,?,?,?)",
            (f[0], f[2], rid, lat, lon, f[17], f[18], "GeoNames CC BY 4.0"),
        )
        for n in range(1, 4 if code == "IN" else 3):
            db.execute(
                "INSERT INTO industrial_zones VALUES(?,?,?,?)",
                (f"Z-{f[0]}-{n}", f[0], f"{f[2]} modeled cluster {n}", "SYNTHETIC"),
            )
    db.executemany(
        "INSERT INTO buyer_plants VALUES(?,?,'SYNTHETIC CITY ASSIGNMENT')",
        PLANTS.items(),
    )
    db.execute("""INSERT INTO headquarters SELECT supplier_id,city_id,'PHASE 2A CITY MATCH'
        FROM suppliers JOIN countries ON headquarters_country=country
        JOIN regions USING(country_code) JOIN cities USING(region_id)
        WHERE headquarters_city=city AND headquarters_state=region""")
    missing = db.execute("""SELECT DISTINCT headquarters_city FROM suppliers
        LEFT JOIN headquarters USING(supplier_id) WHERE city_id IS NULL""").fetchall()
    check(not missing, f"Unmatched HQ {missing}")
    check(
        {c["plant_id"] for c in master.read_rows("scenarios")} == set(PLANTS),
        "Plant mismatch",
    )
    check(not db.execute("PRAGMA foreign_key_check").fetchall(), "Orphan geography")
    return {
        "sources": provenance,
        "point_in_region_passed": len(ids),
        "real_data": "GeoNames city points, Natural Earth Admin 1 boundaries",
        "simulation": "Buyer assignments and cluster labels only. No facility coordinates.",
    }


TABLES = "countries regions cities headquarters industrial_zones buyer_plants".split()


def build():
    db = sqlite3.connect(":memory:")
    with sqlite3.connect(
        (master.OUTPUT / "synthetic_master.sqlite").as_uri() + "?mode=ro", uri=True
    ) as src:
        src.backup(db)
    src.close()
    db.execute("PRAGMA foreign_keys=ON")
    report = reference(db)
    report["counts"] = {
        t: db.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in TABLES
    }
    check(report["counts"]["headquarters"] == 700, "Supplier count")
    db.commit()
    export(db, OUT, TABLES)
    with sqlite3.connect(OUT / "geography.sqlite") as dest:
        db.backup(dest)
    dest.close()
    (OUT / "validation.json").write_text(json.dumps(report, indent=2), encoding="utf8")
    print("2B.1 PASS", report["counts"])
    return db


if __name__ == "__main__":
    build().close()
