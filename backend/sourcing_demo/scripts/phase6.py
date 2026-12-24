"""Offline sourcing scenario build, verification and publication."""

import argparse
import tempfile
import json
from pathlib import Path
from contextlib import closing

if __package__:
    from . import incident_pipeline as prior, sourcing_availability as availability
else:
    import incident_pipeline as prior
    import sourcing_availability as availability
p = prior.p
OUT = p.ROOT / "outputs/phase6"
DB = "synthetic_phase6.sqlite"


def sources():
    hashes = prior.prerequisites()
    raw = json.loads((prior.OUT / "validation.json").read_text())
    digest = p.digest(prior.OUT / prior.DB)
    if (
        raw["status"] != "PASS"
        or raw["inputs"] != hashes
        or raw["database_sha256"] != digest
    ):
        raise ValueError("Phase 5 lineage")
    return {**hashes, prior.DB: digest}


def connect(folder=OUT, readonly=True):
    db = prior.directory.connect(folder / DB, readonly, True)
    db.execute("attach ? as src", ((prior.OUT / prior.DB).as_uri() + "?mode=ro",))
    return db


def initialize(db):
    db.executescript(
        (p.ROOT / "database/schema/phase6.sql").read_text(encoding="utf-8-sig")
    )
    print("Demand and qualifications loaded", flush=True)
    availability.calendar(db)
    db.commit()


if __package__:
    from . import sourcing_optimizer as opt
else:
    import sourcing_optimizer as opt


def put(db, table, *values):
    db.execute(
        f"insert into {table} values(" + ",".join("?" for _ in values) + ")", values
    )


def process(db, m, r):
    key = r["incident"]
    needs = [
        tuple(x)
        for x in db.execute(
            "select day,cumulative from demand where incident=? and additional>0 order by day",
            (key,),
        )
    ]
    offers = m.assess(r, needs)
    base = opt.greedy(offers, needs)
    best, gap = opt.solve(offers, needs)
    robust, _ = opt.solve(offers, needs, True)
    ref = opt.brute(offers, needs, 3000)
    score = opt.score(offers, best, needs)
    if ref and score != ref:
        raise ValueError((key, ref, score))
    greedy_cost = opt.score(offers, base, needs)[1]
    put(db, "verification", key, *(ref or (None, None)), greedy_cost, score[1])
    rankings = []
    for name, x in [
        ("MILP", best),
        ("GREEDY", base),
        ("FAST", opt.greedy(offers, needs, True)),
        ("RISK", robust),
    ]:
        plan = key + "-" + name
        unmet, cost = opt.score(offers, x, needs)
        freight = sum(o["freight"] for o, n in zip(offers, x) if n)
        trials = list(opt.simulate(offers, x, needs, key))
        service = sum(t[2] == 0 for t in trials) * 100
        gaps = sorted(t[2] for t in trials)
        losses = [r["unmitigated"] * v // r["target"] for v in gaps]
        loss = sum(losses) // 100
        status = "FULL" if not unmet else "PARTIAL" if any(x) else "NO_OFFER"
        put(
            db,
            "plans",
            plan,
            key,
            name,
            status,
            r["target"] - unmet,
            unmet,
            cost - freight,
            freight,
            cost,
            gap if name == "MILP" else None,
            cost + loss,
            cost + losses[94],
            service,
            sum(gaps) / 100,
            None,
            "Deadline coverage, then landed cost and service",
        )
        put(
            db,
            "metrics",
            plan,
            sum(t[3] for t in trials) / 100,
            sum(t[1] for t in trials) / 100,
            gaps[94],
            loss,
            cost + loss,
            service,
        )
        db.executemany(
            "insert into trials values(?,?,?,?,?,?,?)", [(plan, *t) for t in trials]
        )
        rankings.append((unmet, cost, -service, len(rankings), plan, x))
        for o, n in zip(offers, x):
            if not n:
                continue
            stock = min(o["atp"], n)
            minutes = availability.required_minutes(m.cap[o["cap"]], n - stock)
            put(
                db,
                "allocations",
                plan,
                o["rfq"],
                n,
                stock,
                n - stock,
                minutes,
                o["usable"],
                o["price"],
                o["freight"],
            )
    for rank, item in enumerate(sorted(rankings), 1):
        db.execute("update plans set rank=? where id=?", (rank, item[4]))
    unmet, cost, _, _, plan, x = min(rankings)
    day = availability.shift(r["day"], 1)
    expires = min((o["expires"] for o, n in zip(offers, x) if n), default=None)
    status = "SIMULATED_APPROVAL" if not unmet else "REPLAN_REQUIRED"
    put(
        db,
        "decisions",
        key,
        plan,
        status,
        "Coverage drill only. Cancellation unverified."
        if not unmet
        else "Uncovered deadline",
        "Finance" if cost > 85000000 else "Procurement",
        day,
        expires,
        cost,
        cost,
        cost - r["target"] * r["original_price"] if not unmet else None,
        1,
    )
    put(db, "approval_log", key, 1, day, "OFFLINE_REVIEW", "Procurement", status)
    accepted = spend = 0
    actual = []
    if not unmet:
        for o, n in zip(offers, x):
            if not n:
                continue
            q = m.cap[o["cap"]]
            rid = o["rfq"]
            stock = min(n, o["atp"])
            minutes = availability.required_minutes(q, n - stock)
            if (
                day > o["expires"]
                or db.execute(
                    "update main.lots set booked=booked+? where lot=? and booked+?<=atp",
                    (stock, o["lot"], stock),
                ).rowcount
                != 1
            ):
                raise ValueError("Expired or depleted")
            slots = {day: [0, stock]}
            for d, free in db.execute(
                "select day,free-booked from capacity where resource=? and day between ? and ? order by day",
                (q["resource"], day, o["dispatch"]),
            ):
                if not minutes:
                    break
                take = min(minutes, free)
                slots.setdefault(d, [0, 0])[0] = take
                minutes -= take
            if minutes:
                raise ValueError("Capacity exhausted")
            for d, (used, qty) in slots.items():
                if used:
                    db.execute(
                        "update capacity set booked=booked+? where resource=? and day=?",
                        (used, q["resource"], d),
                    )
                put(
                    db, "reservations", plan, rid, q["resource"], d, used, o["lot"], qty
                )
            trial = next(opt.simulate([o], [n], needs, key + str(rid), 1))
            arrival = availability.shift(o["usable"], trial[3])
            accepted += trial[1]
            spend += trial[4]
            actual.append((arrival, trial[1]))
            put(
                db,
                "executions",
                plan,
                rid,
                "SIM6-" + str(rid),
                "SIMULATED",
                n,
                trial[1],
                arrival,
                trial[4],
            )
        put(
            db,
            "approval_log",
            key,
            2,
            day,
            "RESERVE_AND_REPLAY",
            "Simulator",
            "SIMULATED",
        )
    residual = max(
        max(0, v - sum(q for d, q in actual if d <= due)) for due, v in needs
    )
    put(
        db,
        "outcomes",
        key,
        plan,
        accepted,
        residual,
        spend,
        greedy_cost,
        score[1],
        greedy_cost - score[1],
        "NOT_EXECUTED" if unmet else "SHORT" if residual else "ON_TIME",
        None,
    )


def build(folder):
    with closing(connect(folder, False)) as db:
        initialize(db)
        market = availability.Market(db)
        for r in db.execute(
            "select * from requirements where target>0 order by day,incident"
        ):
            process(db, market, r)
        db.commit()


CHECKS = {
    "foreign keys": "pragma main.foreign_key_check",
    "source demand": "select incident,incremental_gap,first_gap,plant,mat from src.inventory except select incident,target,first_need,plant,mat from requirements",
    "capabilities": "select capability,site,supplier_id,plant_id,material_id from p2.eligibility except select cap,site,sid,plant,mat from qualifications",
    "unit and inspection": "select incident from requirements r join p3.materials m using(mat) where unit!=m.unit or inspection!=inspection_days".replace(
        "where unit", "where r.unit"
    ),
    "contract": "select incident from permissions p join requirements r using(incident) left join p4.permissions x on p.doc=x.doc and action='BACKUP' where p.doc!=r.doc or backup is not x.decision or credit_paise!=0",
    "quantity": "select incident from requirements left join (select incident,sum(additional) n from demand group by incident) using(incident) where target!=coalesce(n,0)",
    "history": "select incident from risk_inputs join requirements using(incident) where history_through>=day or financial_available>day",
    "authority": "select id from rfqs r left join p6.authority a on a.contact=r.contact and a.action='PRICE' where a.contact is null or r.issued not between valid_from and valid_to",
    "quotes": "select r.id from rfqs r join candidates c using(incident,cap) join qualifications q using(cap) join quotes v on v.rfq=r.id join requirements i using(incident) where not eligible or shock or q.sid=i.sid or v.qty>atp+ctp or v.qty<moq or v.qty%pack!=0 or v.usable>valid_to or v.usable>approved_until or v.issued>v.expires or v.usable!=date(v.dispatch,'+'||(transit+inspection)||' days')",
    "allocations": "select plan from allocations a join quotes v on v.rfq=a.rfq and revision=2 join rfqs r on r.id=a.rfq join qualifications q using(cap) join candidates c using(incident,cap) where a.qty>v.qty or a.qty<q.moq or a.qty%pack!=0 or a.price!=v.price or stock>atp or production>ctp or stock+production!=a.qty or a.minutes>c.free_minutes or a.usable!=v.usable",
    "cost": "select id from plans left join (select plan,sum(qty*price+freight) total from allocations group by plan) on id=plan where landed!=coalesce(total,0) or landed!=purchase+freight",
    "bookings": "select resource,day,booked from capacity where booked>0 except select resource,day,sum(minutes) from reservations group by resource,day having sum(minutes)>0",
    "stock": "select lot from main.lots left join (select lot,sum(stock) n from reservations group by lot) using(lot) where booked!=coalesce(n,0) or booked>atp",
    "execution": "select plan from executions e join decisions using(plan) join quotes v on v.rfq=e.rfq and revision=2 where day>expires or decision!='SIMULATED_APPROVAL' or accepted>e.qty or e.spend!=e.qty*v.price+v.freight",
    "minutes": "select a.plan from allocations a join executions e using(plan,rfq) left join (select plan,rfq,sum(minutes) used,sum(stock) n from reservations group by plan,rfq) using(plan,rfq) where a.minutes is not used or stock is not n",
    "bounds": "select plan from reservations join capacity using(resource,day) where booked>free or minutes>booked",
    "optimizer": "select * from verification where solver_cost>baseline_cost or solver_cost!=reference_cost",
    "risk": "select plan from trials group by plan having count(*)!=100 or min(shortfall)<0",
    "selected": "select incident from decisions join plans on plan=id where rank!=1 or spend!=landed or (unmet>0 and decision!='REPLAN_REQUIRED')".replace(
        "select incident", "select decisions.incident"
    ),
}
EXPORTS = {
    "requirements": "requirements",
    "qualifications": "qualifications",
    "inventory": "lots",
    "candidates": "candidates",
    "offers": "supplier_offers",
    "internal_options": "alternatives",
    "plans": "plans",
    "recommendations": "portfolio",
    "selected_lines": "selected_lines",
    "reservations": "reservations",
    "execution": "executions",
    "outcomes": "outcomes",
    "verification": "verification",
}


def audit(folder, write=False):
    with closing(connect(folder)) as db:
        prior.directory.check(db, CHECKS)
        counts = {
            t: db.execute(f"select count(*) from main.{t}").fetchone()[0]
            for t in [
                "requirements",
                "qualifications",
                "capacity",
                "lots",
                "candidates",
                "rfqs",
                "quotes",
                "plans",
                "allocations",
                "trials",
                "reservations",
                "executions",
                "decisions",
                "outcomes",
            ]
        }
        if (
            counts["requirements"] != 9241
            or counts["decisions"] != 840
            or counts["outcomes"] != 840
            or counts["trials"] != 336000
        ):
            raise ValueError(counts)
        for x in db.execute("""select p.id,p.unmet,max(max(0,d.cumulative-coalesce((select sum(qty) from allocations a where a.plan=p.id and a.usable<=d.day),0))) actual
   from plans p join demand d using(incident) where d.additional>0 group by p.id"""):
            if x["unmet"] != x["actual"]:
                raise ValueError(x["id"])
        report = dict(
            label="SYNTHETIC",
            status="PASS",
            inputs=sources(),
            database_sha256=p.digest(folder / DB),
            counts=counts,
            checks=list(CHECKS),
            sha256={},
            results=dict(
                db.execute("select status,count(*) from outcomes group by status")
            ),
        )
        for name, t in EXPORTS.items():
            path = folder / (name + ".csv")
            if write:
                prior.directory.export(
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
                prior.directory.publish(folder, OUT)
    print("PASS")


if __name__ == "__main__":
    main()
