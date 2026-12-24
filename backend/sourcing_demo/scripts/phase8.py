"""SupplyGuard synthetic decision replay. All amounts in INR paise."""

from datetime import datetime, timedelta
from hashlib import sha256
import argparse
import json
import tempfile
from contextlib import closing
from pathlib import Path

if __package__:
    from . import phase7 as prev
else:
    import phase7 as prev
p = prev.p
OUT = p.ROOT / "outputs/phase8"
DB = "synthetic_phase8.sqlite"


def sources():
    hashes = prev.sources()
    report = json.loads((prev.OUT / "validation.json").read_text())
    digest = p.digest(prev.OUT / prev.DB)
    if (
        report["inputs"] != hashes
        or report["database_sha256"] != digest
        or report["status"] != "PASS"
    ):
        raise ValueError("Phase 7 mismatch")
    return {**hashes, prev.DB: digest}


def connect(folder=OUT, readonly=True):
    db = prev.prev.prior.directory.connect(folder / DB, readonly, True)
    for alias, file in [
        ("src", prev.prev.prior.OUT / prev.prev.prior.DB),
        ("fin", prev.OUT / prev.DB),
        ("s6", prev.prev.OUT / prev.prev.DB),
    ]:
        db.execute(f"attach ? as {alias}", (file.as_uri() + "?mode=ro",))
    db.execute("pragma temp_store=memory")

    return db


def validate(db, n):
    checks = (
        (p.ROOT / f"database/schema/phase8_{n}.sql")
        .read_text(encoding="utf-8-sig")
        .split("-- VALIDATE")[1]
    )
    for sql in checks.strip().strip(";").split(";"):
        row = db.execute(sql).fetchone()
        if row:
            raise ValueError((sql, tuple(row)))

    if n == 3:
        for row in db.execute("select version,selected,snapshot from approvals"):
            option = db.execute(
                "select * from comparisons where option_id=?", (row["selected"],)
            ).fetchone()
            lines = db.execute(
                "select * from option_allocations where plan=? order by rfq",
                (option["plan"],),
            ).fetchall()
            if row["snapshot"] != snapshot(row["version"], option, lines):
                raise ValueError("Stale approval snapshot " + row["version"])


def stage(db, n):
    sql = (
        (p.ROOT / f"database/schema/phase8_{n}.sql")
        .read_text(encoding="utf-8-sig")
        .split("-- VALIDATE")[0]
    )
    db.executescript(sql)
    if n == 3:
        workflow(db)
    validate(db, n)
    db.commit()
    print("Validated batch", n, flush=True)


def snapshot(version, option, lines):
    return sha256(
        json.dumps(
            [version, dict(option), [tuple(x) for x in lines]], sort_keys=True
        ).encode()
    ).hexdigest()


def deadline(start, severity, *limits):
    minutes = {
        "CRITICAL": 60,
        "HIGH": 240,
        "MODERATE": 480,
        "LOW": 1440,
        "VERY_LOW": 1440,
    }[severity]
    return min(
        [start + timedelta(minutes=minutes)]
        + [datetime.fromisoformat(day + " 18:00") for day in limits if day]
    )


def workflow(db):
    tiers = list(db.execute("select role,ceiling from fin.authority order by ceiling"))
    teams = [x[0] for x in db.execute("select name from departments order by name")]
    grants = {
        "Procurement": ["MONITOR", "REQUEST_QUOTES", "BACKUP", "SPLIT", "WAIT"],
        "Finance": ["MONITOR", "BACKUP", "SPLIT", "WAIT", "REQUEST_QUOTES"],
        "Legal": ["MONITOR", "WAIT", "BACKUP", "SPLIT", "REQUEST_QUOTES"],
        "Production": ["WAIT", "BACKUP", "SPLIT", "REQUEST_QUOTES", "MONITOR"],
    }
    for (plant,) in db.execute("select plant from p3.plants order by plant"):
        for team in teams:
            for index, (role, ceiling) in reversed(list(enumerate(tiers))):
                prefix = plant + "-" + team.replace(" ", "_") + "-"
                person = prefix + str(index)
                manager = prefix + str(index + 1) if index + 1 < len(tiers) else None
                prev.put(
                    db,
                    "employees",
                    person,
                    plant,
                    team,
                    role,
                    manager,
                    person.lower() + "@buyer.example",
                    "2024-01-01",
                    "2027-06-30",
                    "DUTY",
                )
                if manager and index == 0:
                    prev.put(
                        db, "delegations", person, manager, "2025-01-01", "2025-01-21"
                    )
                for action in grants.get(team, []):
                    prev.put(
                        db,
                        "authority",
                        person,
                        action,
                        ceiling,
                        "2024-01-01",
                        "2027-06-30",
                    )
    for r in db.execute(
        """select r.*,c.first_need,c.decision_due from recommendations r join decision_cases c using(incident) where status!='SCREENED' order by r.version"""
    ):
        key = r["version"]
        sample = int(sha256(key.encode()).hexdigest()[:8], 16)
        options = db.execute(
            "select * from comparisons where version=? order by preference", (key,)
        ).fetchall()
        selected = options[0]
        reason = None
        # Simulated reviewer may substitute a higher-service qualified allocation before any signatures.
        if r["status"] == "REVIEW" and r["plan"]:
            for alternative in options[1:]:
                if (
                    alternative["status"] == "REVIEW"
                    and alternative["plan"]
                    and alternative["service_bp"] >= selected["service_bp"] + 500
                    and alternative["cost"] * 100 <= r["cost"] * 102
                    and db.execute(
                        "select sid from option_allocations where plan=? except select sid from option_allocations where plan=?",
                        (alternative["plan"], r["plan"]),
                    ).fetchone()
                ):
                    selected = alternative
                    reason = "Simulated service priority: gain at least 5 percentage points within 2% expected cost premium"
                    break
        lines = db.execute(
            "select * from option_allocations where plan=? order by rfq",
            (selected["plan"],),
        ).fetchall()
        digest = snapshot(key, selected, lines)
        basis = max(selected["spend"], r["unmitigated"])
        start = datetime.fromisoformat(r["as_of"] + " 09:00")
        expiry = min(selected["expires"] or "2027-06-30", "2027-06-30") + " 18:00:00"
        due = deadline(
            start,
            r["severity"],
            expiry[:10],
            r["first_need"],
            r["decision_due"] if r["revision"] == 1 else None,
        )
        request = "REQ-" + key
        status = "HOLD"
        decided = None
        if r["status"] == "REVIEW" and due > start:
            required = ["Procurement"]
            if (
                selected["spend"]
                or "EXPOSURE" in selected["reasons"]
                or "FIN_REVIEW" in selected["reasons"]
            ):
                required.append("Finance")
            if "AMENDMENT" in selected["reasons"]:
                required.append("Legal")
            if "URGENT" in selected["reasons"]:
                required.append("Production")
            status = "APPROVED"
            for seq, team in enumerate(required, 1):
                employee = db.execute(
                    """select e.employee,e.manager,coalesce(d.delegate,e.employee) reviewer from employees e join authority h using(employee)
     left join delegations d on d.employee=e.employee and ? between d.start and d.expiry
     where e.plant=? and e.department=? and h.action=? and h.ceiling>=? and ? between h.valid_from and h.valid_to order by h.ceiling limit 1""",
                    (
                        r["as_of"],
                        r["plant"],
                        team,
                        selected["action"],
                        basis,
                        r["as_of"],
                    ),
                ).fetchone()
                assigned, manager, reviewer = employee
                at = start + timedelta(minutes=seq * 8)
                if seq == 1 and sample % 17 == 0 and manager and manager != reviewer:
                    status = "ESCALATED"
                    prev.put(
                        db,
                        "escalations",
                        request,
                        reviewer,
                        manager,
                        str(start + (due - start) / 2),
                        str(due),
                        "No response by deadline",
                    )
                    at = due
                elif seq == 1 and sample % 23 == 0:
                    status = "REJECTED"
                elif seq == 1 and sample % 29 == 0:
                    status = "RETURNED"
                decided = str(at)
                prev.put(
                    db,
                    "approval_steps",
                    request,
                    seq,
                    team,
                    assigned,
                    reviewer,
                    status,
                    decided,
                )
                if status != "APPROVED":
                    break
        prev.put(
            db,
            "approvals",
            request,
            key,
            r["option_id"],
            selected["option_id"],
            selected["spend"],
            basis,
            str(start),
            str(due),
            decided,
            status,
            digest,
            reason,
            expiry,
        )


EXPORTS = "decision_cases versions risk_assessments recommendations comparisons option_allocations approvals approval_steps escalations communications negotiations executions outcome_comparison audit_events current_cases questions answer_keys conflicts evidence reviewer_choices application_inputs decision_history additional_actions disruption_links supplier_context".split()


def build(folder):
    with closing(connect(folder, False)) as db:
        for n in range(1, 5):
            stage(db, n)


def audit(folder, write=False):
    with closing(connect(folder)) as db:
        if db.execute("pragma main.integrity_check").fetchone()[0] != "ok":
            raise ValueError("Integrity")
        for n in range(1, 5):
            validate(db, n)
        counts = {
            t: db.execute(f"select count(*) from main.{t}").fetchone()[0]
            for t in EXPORTS
            + [
                "conversations",
                "employees",
                "actions",
                "policies",
                "authority",
                "delegations",
                "policy_results",
            ]
        }
        report = dict(
            label="SYNTHETIC",
            status="PASS",
            inputs=sources(),
            database_sha256=p.digest(folder / DB),
            counts=counts,
            sha256={},
            results=dict(
                db.execute(
                    "select status,count(*) from approvals group by status order by status"
                )
            ),
        )
        for t in EXPORTS:
            path = folder / (t + ".csv")
            if write:
                prev.prev.prior.directory.export(
                    db, path, "select * from main." + t + " order by 1,2"
                )
            report["sha256"][path.name] = p.digest(path)
        manifest = folder / "validation.json"
        if write:
            manifest.write_text(json.dumps(report, indent=2))
        elif json.loads(manifest.read_text()) != report:
            raise ValueError("manifest mismatch")
        return report


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--verify", action="store_true")
    parser.add_argument("--repeat", action="store_true")
    a = parser.parse_args()
    OUT.mkdir(exist_ok=True)
    if a.verify or a.repeat:
        report = audit(OUT)
    if not a.verify or a.repeat:
        with tempfile.TemporaryDirectory(dir=OUT) as tmp:
            folder = Path(tmp)
            before = sources()
            build(folder)
            check = audit(folder, True)
            if before != check["inputs"]:
                raise ValueError("Source changed")
            if a.repeat:
                if check != report:
                    raise ValueError("Rebuild mismatch")
                print("REBUILD MATCH")
            else:
                prev.prev.prior.directory.publish(folder, OUT)
    print("PASS")


if __name__ == "__main__":
    main()
