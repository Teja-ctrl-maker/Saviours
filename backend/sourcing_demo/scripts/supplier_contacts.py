"""Synthetic supplier directory. Validate before processing any conversations."""

import csv
import json
import os
import sqlite3
import tempfile
from pathlib import Path
from contextlib import closing

if __package__:
    from . import phase5 as p
else:
    import phase5 as p
OUT = p.OUT / "contacts"
DB = "contacts.sqlite"
BASE = p.OUT / p.DB
ROLES = {
    "DIRECTOR": (
        "Executive",
        None,
        ("SIGN", "FM", "EXTENSION", "PRICE", "ETA", "QUALITY"),
    ),
    "ACCOUNT": ("Commercial", "DIRECTOR", ("EXTENSION", "PRICE", "ETA")),
    "QUALITY": ("Quality", "DIRECTOR", ("QUALITY",)),
    "LOGISTICS": ("Logistics", "ACCOUNT", ("ETA",)),
    "LEGAL": ("Contracts", "DIRECTOR", ("FM", "EXTENSION")),
    "SITE": ("Operations", "ACCOUNT", ("ETA", "QUALITY")),
}
FIRST = "Asha Ravi Neha Priya Arjun Kiran Sana Omar Ethan Lina Iris Leon Mei Hana Yuki Daniel Ada Bruno Clara Ivan Noor Samira".split()
LAST = "Rao Das Mehta Sen Iyer Shah Nair Patel Kapoor Tan Lee Park Chen Silva Costa Khan Weber Kim Rossi Mori Rahman Singh Gupta Kumar".split()


def sources():
    hashes = p.fingerprints()
    manifest = json.loads((p.OUT / "validation.json").read_text())
    if (
        manifest["inputs"] != hashes
        or p.digest(BASE) != manifest["database_sha256"]
        or manifest["status"] != "PASS"
    ):
        raise ValueError("Phase 5A-E must pass")
    return {**hashes, BASE.name: manifest["database_sha256"]}


def connect(file, readonly=True, contacts=False):
    db = sqlite3.connect(
        file.as_uri() + ("?mode=ro" if readonly else "?mode=rwc"), uri=True
    )
    db.row_factory = sqlite3.Row
    db.execute("pragma foreign_keys=on")
    db.execute("pragma cache_size=-64000")
    for n, src in enumerate([*p.SOURCES, BASE] + ([OUT / DB] if contacts else []), 2):
        db.execute(f"attach ? as p{n}", (src.as_uri() + "?mode=ro",))
    return db


def check(db, tests):
    if db.execute("pragma main.integrity_check").fetchone()[0] != "ok":
        raise ValueError("integrity")
    for name, sql in tests.items():
        row = db.execute(sql).fetchone()
        if row:
            raise ValueError((name, tuple(row)))


def export(db, path, sql):
    cur = db.execute(sql)
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["label"] + [x[0] for x in cur.description])
        w.writerows(("SYNTHETIC", *x) for x in cur)


def publish(stage, out):
    files = sorted(stage.iterdir(), key=lambda f: f.name == "validation.json")
    old = stage / "previous"
    old.mkdir()
    moved = []
    try:
        for f in files:
            dest = out / f.name
            if dest.exists():
                os.replace(dest, old / f.name)
            moved.append(dest)
            os.replace(f, dest)
    except BaseException:
        for dest in reversed(moved):
            if (old / dest.name).exists():
                os.replace(old / dest.name, dest)
            else:
                dest.unlink(missing_ok=True)
        raise


def generate(db):
    db.executescript("""
 create table metadata(label,cutoff);
 insert into metadata values('SYNTHETIC','2027-06-30');
 create table contacts(id text primary key,sid,site,name,role,department,manager references contacts,email unique,timezone,language,hours,start,expiry,status,level,unique(sid,site,role));
 create index role_lookup on contacts(sid,role);
 create table authority(contact references contacts,action,scope,valid_from,valid_to,primary key(contact,action));
 create table escalations(contact references contacts,reason,target references contacts,after_hours,primary key(contact,reason));
 create table departments(sid,department,head references contacts,parent,primary key(sid,department));
 create table assignments(po text primary key,doc,site_contact references contacts,commercial references contacts,signatory references contacts);
 """)
    sites = {}
    for sid, site, zone, year in db.execute(
        "select supplier_id,site,timezone,opened_year from p2.facilities join p2.industrial_zones using(zone_id) join p2.cities using(city_id) order by site"
    ):
        sites.setdefault(sid, []).append((site, zone, year))
    for sid, role, onboard, tz, year in db.execute(
        """select supplier_id,network_role,onboarding_date,timezone,established_year from p2.suppliers join p2.headquarters using(supplier_id) join p2.cities using(city_id) order by supplier_id"""
    ):
        direct = role == "Direct"
        for job, site, zone, opened in [
            (j, None, tz, year) for j in ROLES if j != "SITE"
        ] + [("SITE", *x) for x in sites[sid]]:
            dept, parent, actions = ROLES[job]
            cid = (site or sid) + "/" + job
            manager = sid + "/" + parent if parent else None
            start = max(onboard or "2023-01-01", f"{opened}-01-01")
            name = (
                FIRST[p.sim.draw(cid, len(FIRST))]
                + " "
                + LAST[p.sim.draw(cid + "last", len(LAST))]
            )
            email = (
                job
                + ("." + site.split("-")[-1] if site else "")
                + "@"
                + sid
                + ".example"
            ).lower()
            db.execute(
                "insert into contacts values(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    cid,
                    sid,
                    site,
                    name,
                    job,
                    dept,
                    manager,
                    email,
                    zone,
                    "en",
                    "09:00-18:00",
                    start,
                    "2027-12-31",
                    "ACTIVE" if direct else "INTERNAL_ONLY",
                    3 if not parent else 1 if parent == "ACCOUNT" else 2,
                ),
            )
            if direct:
                for action in actions:
                    db.execute(
                        "insert into authority values(?,?,?,?,?)",
                        (cid, action, site or sid, start, "2027-12-31"),
                    )
            if manager:
                for reason, target, hours in [
                    ("NO_REPLY", manager, 24),
                    ("CRITICAL", sid + "/DIRECTOR", 2),
                ]:
                    db.execute(
                        "insert into escalations values(?,?,?,?)",
                        (cid, reason, target, hours),
                    )
            if not site:
                db.execute(
                    "insert into departments values(?,?,?,?)",
                    (sid, dept, cid, ROLES[parent][0] if parent else None),
                )
        db.execute(
            "insert into departments values(?,?,?,?)",
            (sid, "Operations", sid + "/ACCOUNT", "Commercial"),
        )
    db.execute(
        """insert into assignments select po,doc,site||'/SITE',sid||'/ACCOUNT',sid||'/DIRECTOR' from p5.purchase_orders order by po"""
    )


def permits(db, cid, sid, site, action, day, prefix="main"):
    if prefix not in ("main", "p6"):
        raise ValueError(prefix)
    return bool(
        db.execute(
            f"""select 1 from {prefix}.authority a join {prefix}.contacts c on a.contact=c.id
 where c.id=? and c.sid=? and (c.site is null or c.site=?) and action=? and ? between valid_from and valid_to and status='ACTIVE'""",
            (cid, sid, site, action, day),
        ).fetchone()
    )


TESTS = {
    "foreign keys": "pragma main.foreign_key_check",
    "supplier coverage": "select supplier_id from p2.suppliers except select sid from contacts",
    "facility coverage": "select supplier_id,site from p2.facilities except select sid,site from contacts where role='SITE'",
    "size": "select sid from contacts join p2.suppliers on sid=supplier_id group by sid having count(*)>employee_count",
    "tree": """select c.id from contacts c left join contacts m on c.manager=m.id where (c.manager is null)!=(c.role='DIRECTOR') or c.sid!=m.sid or c.level>=m.level or c.email not like '%.example' or c.start>c.expiry""",
    "department": "select c.id from contacts c left join departments d using(sid,department) where d.head is null",
    "escalation": "select contact from escalations join contacts a on contact=a.id join contacts b on target=b.id where a.sid!=b.sid or a.level>=b.level or after_hours<=0",
    "limits": """select contact from authority join contacts on contact=id where status!='ACTIVE' or (action='SIGN' and role!='DIRECTOR') or valid_from<start or valid_to>expiry""",
    "contract coverage": """select po from p5.purchase_orders p left join assignments x using(po) left join contacts s on s.id=x.site_contact left join p4.versions v on v.doc=x.doc left join p4.agreements a on a.id=v.id
 where x.doc is not p.doc or s.site is not p.site or s.sid is not p.sid or a.party is not p.sid or ordered not between s.start and s.expiry""",
    "authority on message day": """select message_id from p2.messages m join p5.purchase_orders p on order_id=po join assignments x using(po)
 left join authority a on contact=case when kind='OFFER' then commercial else site_contact end and action=case when kind='OFFER' then 'PRICE' else 'ETA' end
 where direction='IN' and (contact is null or sent not between valid_from and valid_to)""",
}


def verify():
    report = json.loads((OUT / "validation.json").read_text())
    if (
        report["inputs"] != sources()
        or report["database_sha256"] != p.digest(OUT / DB)
        or report["status"] != "PASS"
    ):
        raise ValueError("Contact validation required")
    with closing(connect(OUT / DB)) as db:
        check(db, TESTS)
    return report


def main():
    OUT.mkdir(exist_ok=True)
    inputs = sources()
    with tempfile.TemporaryDirectory(dir=OUT) as tmp:
        stage = Path(tmp)
        with closing(connect(stage / DB, False)) as db:
            generate(db)
            check(db, TESTS)
            counts = {
                t: db.execute("select count(*) from " + t).fetchone()[0]
                for t in [
                    "contacts",
                    "departments",
                    "escalations",
                    "authority",
                    "assignments",
                ]
            }
            if counts["assignments"] != 59915:
                raise ValueError(counts)
            for t in counts:
                export(db, stage / (t + ".csv"), "select * from " + t + " order by 1,2")
            db.commit()
        report = dict(
            status="PASS",
            label="SYNTHETIC",
            inputs=inputs,
            counts=counts,
            checks=list(TESTS),
            database_sha256=p.digest(stage / DB),
        )
        (stage / "validation.json").write_text(json.dumps(report, indent=2))
        publish(stage, OUT)
    print("PASS", verify()["counts"])


if __name__ == "__main__":
    main()
