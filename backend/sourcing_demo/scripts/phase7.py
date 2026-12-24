"""SupplyGuard synthetic financial replay. All amounts in INR paise."""

import math
import argparse
import json
import tempfile
from contextlib import closing
from pathlib import Path

if __package__:
    from . import phase6 as prev
else:
    import phase6 as prev
p = prev.p
OUT = p.ROOT / "outputs/phase7"
DB = "synthetic_phase7.sqlite"


def sources():
    hashes = prev.sources()
    report = json.loads((prev.OUT / "validation.json").read_text())
    digest = p.digest(prev.OUT / prev.DB)
    if (
        report["inputs"] != hashes
        or report["database_sha256"] != digest
        or report["status"] != "PASS"
    ):
        raise ValueError("Phase 6 mismatch")
    return {**hashes, prev.DB: digest}


def connect(folder=OUT, readonly=True):
    db = prev.prior.directory.connect(folder / DB, readonly, True)
    for alias, file in [
        ("src", prev.prior.OUT / prev.prior.DB),
        ("s6", prev.OUT / prev.DB),
    ]:
        db.execute(f"attach ? as {alias}", (file.as_uri() + "?mode=ro",))
    db.execute("pragma temp_store=memory")
    db.create_function("ceil", 1, math.ceil)
    return db


def rounded(n, d):
    if d <= 0:
        raise ValueError("denominator")
    return (1 if n >= 0 else -1) * ((2 * abs(n) + d) // (2 * d))


def validate(db, n):
    checks = (
        (p.ROOT / f"database/schema/phase7_{n}.sql")
        .read_text(encoding="utf-8-sig")
        .split("-- VALIDATE")[1]
    )
    for sql in checks.strip().strip(";").split(";"):
        row = db.execute(sql).fetchone()
        if row:
            raise ValueError((sql, tuple(row)))


def stage(db, n):
    sql = (
        (p.ROOT / f"database/schema/phase7_{n}.sql")
        .read_text(encoding="utf-8-sig")
        .split("-- VALIDATE")[0]
    )
    db.executescript(sql)
    if n == 3:
        simulate(db)
    if n == 4:
        decide(db)
    validate(db, n)
    db.commit()
    print("Validated batch", n, flush=True)


def tail(values):
    x = sorted(values)
    k = max(1, (len(x) + 19) // 20)
    return rounded(sum(x), len(x)), x[max(0, len(x) - k - 1)], rounded(sum(x[-k:]), k)


def simulate(db):
    from collections import defaultdict
    from random import Random

    trials = defaultdict(list)
    for plan, miss, delay in db.execute(
        "select plan,shortfall,delay from s6.trials order by plan,trial"
    ):
        trials[plan].append((miss, delay))
    data = db.execute("""select c.*,p.id plan,p.landed,p.unmet,e.inventory_value,e.supplied,e.storage_days,e.writeoff,
 coalesce(b.advance,0) advance,coalesce(b.ecl,0) ecl,b.missing from cases c join s6.plans p using(incident)
 join excess e on e.plan=p.id left join (select plan,sum(advance) advance,sum(expected_loss) ecl,sum(expected_loss is null) missing from risk group by plan) b on b.plan=p.id order by c.incident,p.id""")
    seen = set()
    for r in data:
        key = r["incident"]
        target = r["target"]
        gross = r["unmitigated"]
        if key not in seen:
            seen.add(key)
            for name, loss in [("WAIT", gross), ("UNDISRUPTED", 0)]:
                put(
                    db,
                    "scenarios",
                    key + "-" + name,
                    key,
                    None,
                    name,
                    0,
                    0,
                    0,
                    0,
                    0,
                    0,
                    loss,
                    loss,
                    loss,
                    loss,
                    int(name == "UNDISRUPTED") * 10000,
                    r["scope"],
                    0,
                )
        plan = r["plan"]
        draws = trials[plan]
        for mode, pct in [("RETAIN", 0), ("REDUCE_HALF", 50), ("CANCEL", 100)]:
            qty = min(target, r["supplied"], r["original_qty"]) * pct // 100
            credit = qty * r["original_price"]
            extra = max(0, r["inventory_value"] - credit)
            days = r["storage_days"]
            storage = rounded(extra * 8 * (days or 0), 36500)
            finance = rounded(extra * 12 * (days or 0), 36500)
            writeoff = max(0, (r["writeoff"] or 0) - credit)
            fee = rounded(credit, 50) if pct else 0
            fixed = r["landed"] - credit + fee + storage + finance + writeoff + r["ecl"]
            scope = (
                "PARTIAL"
                if r["scope"] == "PARTIAL" or (extra and days is None) or r["missing"]
                else "MODELED"
            )
            # Repeated trials with a common cost shock for each incident.
            rng = Random(key)
            values = [
                fixed + rounded(gross * gap * rng.randint(80, 120), target * 100)
                for _ in range(10)
                for gap, _ in draws
            ]
            mean, var, cvar = tail(values)
            residual = mean - fixed
            put(
                db,
                "scenarios",
                plan + "-" + mode,
                key,
                plan,
                mode,
                r["landed"],
                credit,
                fee,
                storage,
                finance,
                writeoff,
                residual,
                mean,
                var,
                cvar,
                100 * sum(g == 0 for g, _ in draws),
                scope,
                r["ecl"],
            )


def put(db, table, *values):
    db.execute(
        f"insert into {table} values(" + ",".join("?" for _ in values) + ")", values
    )


def decide(db):
    for row in db.execute("""select c.incident,c.day,c.plant,c.scope,c.target,c.confidence,c.unmitigated,c.doc,
 coalesce(sum(i.units),0) units from cases c left join impacts i using(incident) group by c.incident order by c.day,c.incident"""):
        key, day, plant, scope, target, confidence, gross, doc, units = row
        reasons = []
        if scope == "PARTIAL":
            reasons.append("INCOMPLETE_COST")
        if confidence < 0.85:
            reasons.append("CONFIDENCE")
        if gross > 85000000:
            reasons.append("EXPOSURE")
        if not target:
            choice = "MONITOR"
            best = None
            cost = gross
            spend = 0
        else:
            best = db.execute(
                "select * from rankings where incident=? and weight=50 and position=1",
                (key,),
            ).fetchone()
            choice = best["mode"]
            cost = best["mean_loss"]
            spend = best["landed"]
            if best["scope"] == "PARTIAL":
                reasons.append("INCOMPLETE_MODEL")
            if choice == "RETAIN":
                reasons.append("PROCUREMENT_CONSENT")
            if choice == "WAIT" and units:
                reasons.append("SERVICE_RISK")
            if not db.execute(
                "select 1 from rankings where incident=? and mode='RETAIN'", (key,)
            ).fetchone():
                reasons.append("NO_FULL_COVER")
        budget = db.execute(
            "select available from budgets where plant=? and month=?", (plant, day[:7])
        ).fetchone()[0]
        if spend > budget:
            reasons.append("BUDGET")
        authority = db.execute(
            "select role from authority where ceiling>=? order by ceiling limit 1",
            (max(spend, gross),),
        ).fetchone()[0]
        status = "HOLD" if "BUDGET" in reasons else "REVIEW" if reasons else "SCREENED"
        benefit = (
            gross - cost
            if not reasons or (scope == "MODELED" and "INCOMPLETE_MODEL" not in reasons)
            else None
        )
        put(
            db,
            "decisions",
            key,
            best["id"] if best else None,
            choice,
            spend,
            budget,
            authority,
            status,
            ",".join(reasons),
            cost,
            benefit,
        )
        put(
            db,
            "evaluation",
            key,
            day,
            "STRESS"
            if day >= "2027"
            else "TEST"
            if day >= "2026-07"
            else "VALIDATION"
            if day >= "2026"
            else "TRAIN",
            doc,
            gross,
            choice,
            authority,
            status,
            benefit,
            "REVIEW" if reasons else "ESTIMATE",
            "No unverified credits or realized savings",
        )


EXPORTS = "recommendations scenarios evaluation settlement budgets risk claims ledger cashflows attribution customers liquidity excess offer_cost impacts rankings".split()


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
            for t in EXPORTS + ["materials", "sales", "cases", "quality", "ratios"]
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
                    "select choice||' '||status,count(*) from decisions group by choice,status"
                )
            ),
        )
        for t in EXPORTS:
            path = folder / (t + ".csv")
            if write:
                prev.prior.directory.export(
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
                prev.prior.directory.publish(folder, OUT)
    print("PASS")


if __name__ == "__main__":
    main()
