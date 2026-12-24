"""Build and verify Phase 5G-P. No mail, deployment, or external services."""

import argparse
import json
import tempfile
from pathlib import Path
from contextlib import closing

if __package__:
    from . import (
        supplier_contacts as directory,
        incident_messages as mail,
        incident_risk as risk,
        validate_incidents,
    )
else:
    import supplier_contacts as directory
    import incident_messages as mail
    import incident_risk as risk
    import validate_incidents
p = directory.p
OUT = p.OUT / "intelligence"
DB = "incidents.sqlite"
EXPORTS = {
    "incident_summary": "select * from case_report order by incident",
    "inventory": "select * from inventory order by incident",
    "customer_impact": "select * from customer_impact order by incident,job",
    "financial_review": "select * from routing order by incident",
    "options": "select * from options order by id",
    "approvals": "select * from review_history order by incident,kind",
    "responses": "select * from drafts order by incident",
    "outcomes": "select * from outcomes order by incident",
    "evaluation": "select * from evaluation order by case_id",
    "attachments": "select did,mid,kind,issuer,received,po,filename,sha256,verification from documents order by did",
    "sample_inbox": "select * from inbox where thread in ('THREAD-HIST-000002','THREAD-HIST-000121') order by mid",
}


def connect(folder=OUT, readonly=True):
    return directory.connect(folder / DB, readonly, True)


def prerequisites():
    verified = directory.verify()
    return {**verified["inputs"], directory.DB: verified["database_sha256"]}


def build(folder):
    before = prerequisites()
    with closing(connect(folder, False)) as db:
        db.executescript(
            (p.ROOT / "database/schema/incident_intelligence.sql").read_text(
                encoding="utf-8-sig"
            )
        )
        print("5G-I messages and evidence", flush=True)
        cases = mail.generate(db)
        print("5J-P incident replay", len(cases), flush=True)
        risk.Planner(db).run(cases)
        db.commit()
    if before != prerequisites():
        raise ValueError("Inputs changed during simulation")


def report(folder=OUT, write=False):
    inputs = prerequisites()
    with closing(connect(folder)) as db:
        print("Validating offline dataset", flush=True)
        counts = validate_incidents.validate(db)
        result = dict(
            status="PASS",
            label="SYNTHETIC",
            inputs=inputs,
            database_sha256=p.digest(folder / DB),
            counts=counts,
            checks=list(validate_incidents.CHECKS),
            sha256={},
        )
        for name, sql in {
            "splits": "select split,count(*) from evaluation group by split",
            "actions": "select action,count(*) from options where chosen group by action",
            "reviews": "select status,count(*) from decisions group by status",
            "estimate_scope": "select estimate_status,count(*) from cost_scope group by estimate_status",
            "shortages": "select case when incremental_gap>0 then 'ADDITIONAL' else 'NO_INCREMENT' end,count(*) from inventory group by 1",
            "outcomes": "select resolution,count(*) from outcomes group by resolution",
            "decisions": "select decision,count(*) from reviews group by decision",
        }.items():
            result[name] = dict(db.execute(sql))
        for name, sql in EXPORTS.items():
            path = folder / (name + ".csv")
            if write:
                directory.export(db, path, sql)
            result["sha256"][path.name] = p.digest(path)
        manifest = folder / "validation.json"
        if write:
            manifest.write_text(json.dumps(result, indent=2))
        elif json.loads(manifest.read_text()) != result:
            raise ValueError("Manifest mismatch")
        return result


def evidence(db, incident):
    """Return only the original decision context. No outcome or evaluation labels."""
    row = db.execute(
        "select po,day from incidents where incident=?", (incident,)
    ).fetchone()
    if not row:
        raise LookupError(incident)
    with closing(p.connect()) as base:
        order = p.snapshot(base, *row)
    messages = [
        dict(m)
        for m in db.execute(
            "select mid,day,sender,recipient,subject,body from source_evidence join messages using(mid) where incident=? order by mid",
            (incident,),
        )
    ]
    attachments = [
        dict(m)
        for m in db.execute(
            "select filename,sha256,content from source_evidence join documents using(mid) where incident=? and received<=? order by did",
            (incident, row["day"]),
        )
    ]
    return dict(order=order, messages=messages, attachments=attachments)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verify", action="store_true")
    parser.add_argument("--repeat", action="store_true")
    args = parser.parse_args()
    OUT.mkdir(exist_ok=True)
    if args.verify or args.repeat:
        result = report()
        if args.repeat:
            with tempfile.TemporaryDirectory(dir=OUT) as tmp:
                folder = Path(tmp)
                build(folder)
                if result != report(folder, True):
                    raise ValueError("Repeat build mismatch")
                print("REBUILD MATCH")
    else:
        with tempfile.TemporaryDirectory(dir=OUT) as tmp:
            folder = Path(tmp)
            build(folder)
            result = report(folder, True)
            directory.publish(folder, OUT)
    print(result["status"], result["counts"])


if __name__ == "__main__":
    main()
