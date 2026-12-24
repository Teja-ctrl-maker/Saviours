"""Build Phase 5A-E offline. All source databases are read-only."""

import argparse
import csv
import json
import sqlite3
import tempfile
import os
from hashlib import file_digest
from pathlib import Path
from contextlib import closing

if __package__:
    from . import disruption_events as sim
else:
    import disruption_events as sim
ROOT = Path(__file__).resolve().parents[3]
OUT = ROOT / "outputs/phase5"
DB = "synthetic_phase5.sqlite"
SOURCES = [ROOT / f"outputs/phase{n}/synthetic_phase{n}.sqlite" for n in (2, 3, 4)]


def digest(file):
    with file.open("rb") as f:
        return file_digest(f, "sha256").hexdigest()


def fingerprints():
    hashes = {}
    for n, file in enumerate(SOURCES, 2):
        report = json.loads(file.with_name("validation.json").read_text())
        expected = report["sha256"][file.name] if n == 2 else report["database_sha256"]
        actual = digest(file)
        if actual != expected or report["status"] != "PASS":
            raise ValueError(f"Phase {n} source mismatch")
        hashes[file.name] = actual
    return hashes


def connect(folder=OUT, readonly=True):
    db = sqlite3.connect(
        (folder / DB).as_uri() + ("?mode=ro" if readonly else "?mode=rwc"), uri=True
    )
    db.row_factory = sqlite3.Row
    db.execute("pragma foreign_keys=on")
    for n, file in enumerate(SOURCES, 2):
        db.execute(f"attach ? as p{n}", (file.as_uri() + "?mode=ro",))
    return db


def build(folder):
    hashes = fingerprints()
    with closing(connect(folder, False)) as db:
        if list(
            db.execute("select phase2_sha256,phase3_sha256 from p4.metadata").fetchone()
        ) != list(hashes.values())[:2] or db.execute(
            "select source_sha256 from p3.metadata"
        ).fetchone()[0] != next(iter(hashes.values())):
            raise ValueError("Incompatible source snapshots")
        db.executescript(
            (ROOT / "database/schema/phase5.sql").read_text(encoding="utf-8-sig")
        )
        db.execute(
            "insert into metadata values(?,?,?,?,?,?)",
            ("SYNTHETIC", sim.END, sim.SEED, *hashes.values()),
        )
        db.executescript("""
  insert into purchase_orders
  select po,sid,p.site,p.plant,p.mat,m.unit,p.source,ordered,p.due,p.qty,p.paise,o.cap,c.resource,o.doc,r.deadline,r.state,
  r.completed,p.qty-r.remaining,r.rejected,p.qty-r.remaining-r.rejected,r.remaining,r.assessed,
  case when r.completed is not null and last_release<='2027-06-30' then last_release end
  from p3.purchases p join p3.materials m using(mat) join p4.orders o on ref=po join p4.results r using(ref)
  join p2.capabilities c on capability=o.cap left join (select po,max(release) last_release from p3.lots group by po) using(po) order by po;
  insert into batches select l.po,l.batch,s.dispatch,l.arrival,l.release,l.qty,l.rejected from p3.lots l left join p2.shipments s on l.po=s.order_id and s.batch=l.batch order by l.po,l.batch;
  insert into promises select order_id,revision,recorded,promised,quantity from p2.commitments order by order_id,revision;
  insert into changes select ref,kind,new_value,known,effective,status from p4.amendments join purchase_orders on ref=po order by ref;
  """)
        network = sim.Network(db)
        network.replay()
        sim.replay_orders(db)
        network.stress()
        db.commit()


def snapshot(db, po, as_of):
    """Point-in-time order facts, excluding post-decision receipts, approvals and final penalties."""
    from datetime import date

    date.fromisoformat(as_of)
    p = db.execute("select * from purchase_orders where po=?", (po,)).fetchone()
    if not p or not p["ordered"] <= as_of <= sim.END:
        raise LookupError("Outside available order history")
    change = db.execute("select * from changes where po=?", (po,)).fetchone()
    deadline = sim.effective_due(p["due"], change, as_of)
    revisions = list(
        db.execute(
            "select promised from promises where po=? and recorded<=? order by revision",
            (po, as_of),
        )
    )
    received = accepted = rejected = hold = 0
    dispatched = transit = 0 if p["source"] == "PHASE2" else None
    for b in db.execute("select * from batches where po=?", (po,)):
        if b["dispatch"] and b["dispatch"] <= as_of:
            dispatched += b["qty"]
            if b["arrival"] > as_of:
                transit += b["qty"]
        if b["arrival"] <= as_of:
            received += b["qty"]
            if b["release"] <= as_of:
                accepted += b["qty"] - b["rejected"]
                rejected += b["rejected"]
            else:
                hold += b["qty"]
    return dict(
        po=po,
        as_of=as_of,
        doc=p["doc"],
        original_due=p["due"],
        legal_due=deadline,
        qty=p["qty"],
        previous_promise=revisions[-2][0] if len(revisions) > 1 else None,
        latest_promise=revisions[-1][0] if revisions else None,
        revision_count=max(0, len(revisions) - 1),
        dispatched=dispatched,
        in_transit=transit,
        received=received,
        accepted=accepted,
        rejected=rejected,
        quality_hold=hold,
        outstanding=p["qty"] - received,
    )


EXPORTS = {
    "events": "select * from event_summary order by event",
    "geography": "select * from locations order by event,site",
    "facility_impact": "select * from facility_report order by event,site",
    "propagation": "select * from propagation order by event,direct",
    "order_links": "select * from link_review order by event,po",
    "forecasts": "select i.*,p.sid,p.site,p.plant,p.mat,p.qty,p.unit,p.doc from impacts i join purchase_orders p using(po) order by po",
    "release_status": "select * from order_status order by po",
    "outcomes": "select * from performance order by po",
    "stress_capacity": "select * from stress_capacity order by scenario,resource,day",
}


def audit(folder, export=False):
    if __package__:
        from .validate_phase5 import validate, CHECKS
    else:
        from validate_phase5 import validate, CHECKS
    hashes = fingerprints()
    with closing(connect(folder)) as db:
        if tuple(db.execute("select * from metadata").fetchone()) != (
            "SYNTHETIC",
            sim.END,
            sim.SEED,
            *hashes.values(),
        ):
            raise ValueError("source integrity")
        counts = validate(db)
        report = dict(
            status="PASS",
            label="SYNTHETIC",
            cutoff=sim.END,
            seed=sim.SEED,
            inputs=hashes,
            counts=counts,
            checks=[*CHECKS, "integrity", "coverage", "stress capacity replay"],
            database_sha256=digest(folder / DB),
            sha256={},
        )
        for name, sql in {
            "origins": "select origin,count(*) from main.events group by origin",
            "stress_types": "select kind,count(*) from main.events where origin='STRESS' group by kind",
            "evidence": "select evidence,count(*) from impacts group by evidence",
            "timing": "select timing_evidence,count(*) from link_review group by timing_evidence",
            "unreceived": "select source,count(*) from purchase_orders where outstanding>0 group by source",
            "stress_delay_days": "select forecast_delay_days,count(*) from impacts where scenario!='REPLAY' group by forecast_delay_days",
            "propagation": "select case when exposed_days=0 then 'BUFFERED' else 'EXPOSED' end,count(*) from propagation group by 1",
        }.items():
            report[name] = {str(k): v for k, v in db.execute(sql)}
        report["multi_event_orders"] = db.execute(
            "select count(*) from (select po from links group by po having count(*)>1)"
        ).fetchone()[0]
        for name, sql in EXPORTS.items():
            file = folder / (name + ".csv")
            if export:
                with file.open("w", encoding="utf-8-sig", newline="") as f:
                    cur = db.execute(sql)
                    w = csv.writer(f)
                    w.writerow(["label"] + [c[0] for c in cur.description])
                    w.writerows(("SYNTHETIC", *row) for row in cur)
            report["sha256"][file.name] = digest(file)
        manifest = folder / "validation.json"
        if export:
            manifest.write_text(json.dumps(report, indent=2), encoding="utf8")
        elif json.loads(manifest.read_text()) != report:
            raise ValueError("Snapshot manifest mismatch")
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verify", action="store_true")
    parser.add_argument(
        "--repeat",
        action="store_true",
        help="Build a temporary replica and compare it to the published snapshot",
    )
    args = parser.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    if args.verify or args.repeat:
        report = audit(OUT)
        if args.repeat:
            with tempfile.TemporaryDirectory(dir=OUT) as tmp:
                build(Path(tmp))
                if audit(Path(tmp), True) != report:
                    raise ValueError("Rebuild mismatch")
                print("REBUILD MATCH")
    else:
        with tempfile.TemporaryDirectory(dir=OUT) as tmp:
            stage = Path(tmp)
            build(stage)
            report = audit(stage, True)
            backup = stage / "previous"
            backup.mkdir()
            published = []
            try:
                for name in [*report["sha256"], DB, "validation.json"]:
                    old = backup / name
                    dest = OUT / name
                    if dest.exists():
                        os.replace(dest, old)
                    published.append((dest, old))
                    os.replace(stage / name, dest)
            except BaseException:
                for dest, old in reversed(published):
                    if old.exists():
                        os.replace(old, dest)
                    else:
                        dest.unlink(missing_ok=True)
                raise
    print(report["status"], report["counts"])


if __name__ == "__main__":
    main()
