"""Phase 4 offline contract simulation. No writes to operational databases."""

import argparse
import csv
import json
import os
import sqlite3
import tempfile
from collections import defaultdict
from decimal import Decimal
from hashlib import file_digest
from pathlib import Path

if __package__:
    from . import contract_documents as docs
    from . import contract_rules as r
    from .calculate_erp_penalties import amount_before_and_after_cap
else:
    import contract_documents as docs
    import contract_rules as r
    from calculate_erp_penalties import amount_before_and_after_cap

ROOT = Path(__file__).resolve().parents[3]
OUT = ROOT / "outputs/phase4"
DB = "synthetic_phase4.sqlite"
FIX = ROOT / "database/fixtures/erp_agreements"
INPUTS = [ROOT / f"outputs/phase{n}/synthetic_phase{n}.sqlite" for n in (2, 3)] + [
    FIX / "agreement_register.json",
    FIX / "demo_po_reference.jsonl",
]


def digest(p):
    with p.open("rb") as f:
        return file_digest(f, "sha256").hexdigest()


def hashes():
    return [digest(p) for p in INPUTS]


def connect(out, readonly=False):
    db = sqlite3.connect(
        (out / DB).as_uri() + ("?mode=ro" if readonly else "?mode=rwc"), uri=True
    )
    db.row_factory = sqlite3.Row
    for n, path in enumerate(INPUTS[:2], 2):
        db.execute(f"attach ? as p{n}", (path.as_uri() + "?mode=ro",))
    db.execute("pragma cache_size=-64000")
    return db


def register(db):
    for side in ("BUY", "SALE"):
        for i, m in enumerate(r.METHODS):
            for profile in (1, 2):
                db.execute(
                    "insert into templates values(?,?,?,?)",
                    (f"{side}-{i}-{profile}", side, m, profile),
                )
    for (
        party,
        name,
        side,
        start,
        terms,
        discount,
        reserve,
        advance,
        partial,
        priority,
    ) in db.execute("""
 select supplier_id,legal_name,'BUY',since,payment_days,discount_bp,reservation_pct,advance_pct,1,case when reservation_pct>0 then 1 else 2 end from p2.commercial_terms join p2.suppliers using(supplier_id)
 union all select customer,segment||' '||customer,'SALE','2023-01-01',terms_days,0,0,0,partial_allowed,priority from p3.customers"""):
        i = r.draw(party, 6)
        strict = priority == 1
        family = f"{side}-{i}-{1 if strict else 2}"
        aid = "SG-" + party
        db.execute(
            "insert into agreements values(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                aid,
                party,
                name,
                side,
                family,
                "Procurement" if side == "BUY" else "Sales",
                "BUYER-01",
                start,
                terms,
                discount,
                reserve,
                advance,
                partial,
                priority,
                None,
            ),
        )
        for rev, begin, end in [
            (1, max(start, "2023-01-01"), "2025-12-31"),
            (2, "2026-01-01", "2027-12-31"),
        ]:
            doc = f"{aid}-R{rev}"
            rate = [100000, 30, 120, 50000, 250, 300000][i] * (2 if strict else 1)
            db.execute(
                "insert into versions values(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    doc,
                    aid,
                    rev,
                    begin,
                    end,
                    begin,
                    r.METHODS[i],
                    0 if strict else 2,
                    rate,
                    1500 if strict else 1000,
                    50000000 if strict else 25000000,
                    9600 - 100 * priority + 100 * (rev - 1),
                    2 if strict else 4,
                    50 if partial else 100,
                ),
            )
            for action in (
                "BACKUP",
                "PARTIAL",
                "SUBSTITUTE",
                "TRANSFER",
                "EXPEDITE",
                "RESCHEDULE",
                "FACTORY",
            ):
                db.execute(
                    "insert into permissions values(?,?,?,?,?)",
                    (doc, action, *r.gate(action, side, partial)),
                )
    db.executescript("""
 insert into main.orders select po,doc,plant,mat,site,coalesce(capability,cap),null,null,ordered,p.due,p.qty,paise,source
 from p3.purchases p left join p2.orders h on po=h.order_id left join p3.replenishment using(po)
 join agreements on party=sid join versions using(id) where ordered between valid_from and valid_to and known<=ordered;
 insert into main.orders select s.so,doc,plant,s.sku,null,null,j.job,j.revision,placed,s.due,s.qty,s.price,'CUSTOMER'
 from p3.sales s join p3.jobs j using(so) join p3.products p using(sku) join agreements on party=customer join versions v using(id)
 where placed between valid_from and valid_to and known<=placed;
 create index order_doc on orders(doc);
 create index order_job on orders(job);
 create table milestones(ref references orders,day,qty,rejected,evidence,primary key(ref,evidence));
 insert into milestones select po,arrival,qty,rejected,lot from p3.lots where arrival<='2027-06-30';
 insert into milestones select ref,day,sum(d.qty),0,job||'/'||day from p3.deliveries d join main.orders using(job) where day<='2027-06-30' group by job,day;
 create table bom_scope as select distinct sku,plant,b.revision,component,qty,unit,valid_from,valid_to from sales_scope s join p3.bom b on parent=sku and b.revision=s.revision;
 create table substitution_review as select distinct s.party,t.* from sales_scope s join p3.substitutions t using(plant,sku);
 create table obligation_types(kind primary key,section,actor,trigger_name);
 insert into obligation_types values ('DELIVERY','2.1','SELLER','ORDER'),('CONFIRM','2.1','SELLER','ORDER'),('DELAY','2.1','SELLER','LATE'),('REPLACEMENT','2.1','SELLER','REJECT'),('PAYMENT','1.2','PAYER','INVOICE'),('PARTIAL','2.1','SELLER','SPLIT'),('QUALIFICATION','1.2','SELLER','PURCHASE'),('CONTINUITY','1.2','SELLER','OUTAGE');
 """)


def amendments(db):
    signals = {
        ref: sent
        for ref, sent in db.execute(
            "select order_id,min(sent) from p2.messages where kind='DELAY' group by order_id"
        )
    }
    for ref, placed, due, source in db.execute(
        "select ref,placed,due,source from main.orders"
    ):
        if ref in signals:
            requested = max(placed, signals[ref])
            if r.draw(ref + "extend", 100) >= 15:
                continue
            reason = "Supplier delay request"
        elif source == "CUSTOMER" and r.draw(ref + "plan", 100) < 2:
            requested = placed
            reason = "Customer schedule review"
        else:
            continue
        known = r.day(requested, 1)
        if known > r.END:
            continue
        status = (
            "REJECTED" if known > due or r.draw(ref + "status", 5) == 0 else "APPROVED"
        )
        kind = "WAIVER" if r.draw(ref + "kind", 8) == 0 else "EXTENSION"
        new = due if kind == "WAIVER" else r.day(due, 1 + r.draw(ref, 5))
        db.execute(
            "insert into amendments values(?,?,?,?,?,?,?,?,?,?,?)",
            (
                ref,
                kind,
                "2.2" if kind == "WAIVER" else "2.1",
                due,
                new,
                requested,
                known,
                known,
                status,
                "Joint signatories" if status == "APPROVED" else None,
                reason,
            ),
        )


def evaluate(db):
    parts = defaultdict(list)
    for ref, d, n, b, e in db.execute("select * from milestones order by day,evidence"):
        parts[ref].append((d, n, b, e))
    changes = {a["ref"]: a for a in db.execute("select * from amendments")}
    signals = {
        (ref, k): (d, i)
        for ref, k, d, i in db.execute(
            "select order_id,kind,sent,message_id from p2.messages where kind in ('DELAY','CONFIRM') order by sent desc"
        )
    }
    outages = {
        a["order_id"]: a
        for a in db.execute(
            "select * from p2.orders join p2.disruptions using(event_id) where cause=event_type"
        )
    }
    invoices = {a["order_id"]: a for a in db.execute("select * from p2.invoices")}
    types = {k: (s, a) for k, s, a, t in db.execute("select * from obligation_types")}
    assessments = []
    for v in db.execute("""select o.*,a.party,a.partial_allowed,a.side,v.*,p.approved_from,p.approved_until,p.moq,p.pack,p.target_hours
 from main.orders o join versions v using(doc) join agreements a using(id) left join procurement p using(cap)"""):
        ref = v["ref"]
        buy = v["side"] == "BUY"
        due, waive = r.resolve(v["due"], changes.get(ref), r.END, r.END)
        rows = parts[ref]
        qty = v["qty"]
        remaining = qty - sum(x[1] for x in rows)
        rejected = sum(x[2] for x in rows)
        complete = rows[-1][0] if remaining == 0 else None
        late = max(0, r.diff(complete, due)) if complete else None

        def obligation(kind, deadline, observed=None, evidence=None, state=None):
            sec, actor = types[kind]
            party = v["party"] if (actor == "SELLER") == buy else "BUYER-01"
            status = state or (
                ("MET" if observed <= deadline else "BREACH")
                if observed
                else ("PENDING" if deadline > r.END else "REVIEW")
            )
            db.execute(
                "insert into obligations values(?,?,?,?,?,?,?,?)",
                (ref, kind, sec, party, deadline, observed, status, evidence),
            )

        obligation("DELIVERY", due, complete, rows[-1][3] if rows else None)
        obligation(
            "CONFIRM",
            r.day(v["placed"], 3),
            *signals.get((ref, "CONFIRM"), (None, None)),
        )
        if late or (remaining and due < r.END):
            obligation("DELAY", due, *signals.get((ref, "DELAY"), (None, None)))
        if len(rows) > 1 or (rows and remaining):
            obligation(
                "PARTIAL",
                due,
                rows[0][0],
                rows[0][3],
                "MET"
                if v["partial_allowed"]
                and rows[0][1] * 100 >= v["partial_min_pct"] * qty
                else "BREACH",
            )
        if rejected:
            reject = next(x for x in rows if x[2])
            obligation("REPLACEMENT", r.day(reject[0], 10), None, reject[3])
        if buy:
            ok = (
                (v["approved_from"] or "9999")
                <= v["placed"]
                <= (v["approved_until"] or "")
                and qty >= v["moq"]
                and qty % v["pack"] == 0
            )
            obligation(
                "QUALIFICATION",
                v["placed"],
                v["placed"],
                v["cap"],
                "MET" if ok else "REVIEW",
            )
        if ref in invoices:
            inv = invoices[ref]
            obligation("PAYMENT", inv["due"], inv["paid"], ref)
        excused = 0
        assessment = complete
        if ref not in invoices and complete:
            obligation("PAYMENT", None, None, None, "REVIEW")
        if ref in outages:
            event = outages[ref]
            onset = event["started"]
            duration = r.overlap(onset, event["duration_days"], v["placed"], due)
            if (
                duration
                and event["cause"] == "GRID_OUTAGE"
                and v["target_hours"] is not None
            ):
                obligation(
                    "CONTINUITY",
                    r.day(onset, (v["target_hours"] + 23) // 24),
                    None,
                    event["event_id"],
                )
            if late:
                # Explicit synthetic evidence, separate from operational email records.
                issuer = (
                    None
                    if r.draw(ref + "proof", 5) == 0
                    else ("UTILITY" if event["cause"] == "GRID_OUTAGE" else "UPSTREAM")
                )
                notice = r.day(max(onset, v["placed"]), r.draw(ref + "notice", 5))
                mitigation = int(r.draw(ref + "mitigate", 5) != 0)
                days = min(duration, 1 + r.draw(ref + "days", 6))
                decision, excused = r.decide(
                    event["cause"],
                    issuer,
                    onset,
                    notice,
                    v["notice_days"],
                    days,
                    late,
                    mitigation,
                )
                assessment = max(complete, notice)
                if assessment > r.END:
                    decision, excused, assessment, notice = "MISSING", None, None, None
                db.execute(
                    "insert into relief values(?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        ref,
                        event["event_id"],
                        v["site"],
                        event["cause"],
                        onset,
                        issuer,
                        notice,
                        days,
                        mitigation,
                        decision,
                        excused,
                        assessment,
                    ),
                )
        state = (
            "OPEN"
            if remaining
            else "WAIVED"
            if waive
            else "EVIDENCE_REQUIRED"
            if excused is None
            else "CLOSED"
        )
        amounts = (None,) * 4
        if state == "WAIVED":
            amounts = (0, 0, 0, 0)
            assessment = max(complete, changes[ref]["known"])
        elif state == "CLOSED":
            amounts = r.damages(
                v,
                qty,
                v["price"],
                due,
                [(x[0], x[1]) for x in rows],
                excused,
                v["partial_allowed"],
            )
        if ref in changes and changes[ref]["status"] == "APPROVED" and assessment:
            assessment = max(assessment, changes[ref]["known"])
        assessments.append(
            (
                assessment or "9999",
                ref,
                v["id"],
                v["annual_cap"],
                (
                    ref,
                    due,
                    complete,
                    remaining,
                    rejected,
                    late,
                    excused,
                    amounts[0],
                    assessment,
                    *amounts[1:3],
                ),
                amounts[3],
                state,
            )
        )
    used = defaultdict(int)
    for when, ref, aid, cap, row, value, state in sorted(assessments):
        if value is not None:
            key = aid, when[:4]
            value = min(value, cap - used[key])
            used[key] += value
        db.execute(
            "insert into results values(?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (*row, value, state),
        )


def monthly(db):
    buckets = defaultdict(lambda: [0] * 7)
    for x in db.execute(
        """select o.*,r.*,v.otif_bp from main.orders o join results r using(ref) join versions v using(doc) where deadline<='2027-06-30'"""
    ):
        b = buckets[x["doc"], x["deadline"][:7], x["otif_bp"]]
        if x["state"] != "CLOSED" or x["excused"]:
            b[1] += 1
            continue
        b[0] += 1
        b[2] += int(x["late"] == 0)
        b[3] += x["qty"] - x["rejected"]
        b[4] += x["qty"]
        b[5] += x["qty"] * x["price"]
        b[6] += x["assessed"] + x["rejected"] * 50
    for (doc, month, target), (
        n,
        excluded,
        on_time,
        good,
        total,
        value,
        awards,
    ) in sorted(buckets.items()):
        otif = 10000 * on_time // n if n else None
        quality = 10000 * good // total if total else None
        state = (
            "INSUFFICIENT"
            if n < 5
            else "FAIL"
            if otif < target or quality < 9800
            else "PASS"
        )
        credit = (
            r.money(r.charge("sla", 20, value=value))
            if state == "FAIL" and not awards
            else 0
        )
        db.execute(
            "insert into sla values(?,?,?,?,?,?,?,?,?,?,?)",
            (
                doc,
                month,
                n,
                excluded,
                on_time,
                good,
                total,
                otif,
                quality,
                state,
                credit,
            ),
        )


def settle(db):
    db.executescript("""
 create table trace as select po,lot,day,job,so,consumed from p3.supply_chain_impact;
 create index trace_po on trace(po);
 create index trace_so on trace(so);
 create view order_chain as select t.*,b.doc supplier_doc,s.doc customer_doc from trace t join orders b on po=b.ref join orders s on so=s.ref;
 create table remedy_rules(method primary key,section,basis,rate,proof);
 insert into remedy_rules values ('quality','3.2','rejected units',50,'inspection'),('sla','2.3','eligible turnover bp',20,'monthly score'),
 ('minimum_volume','3.2','missing units',25,'signed minimum'),('warranty','3.2','documented paise',null,'replacement invoice'),
 ('procurement','3.2','incremental paise',null,'approved replacement PO'),('freight','3.2','incremental paise',null,'approved freight invoice');
 insert into remedy_rules select distinct method,'2.2','version schedule',null,'completion' from versions;
 create table operational as select * from p3.daily_exposure;
 create table job_risk as select ref,e.* from p3.exposure e join main.orders using(job);
 create index orders_cap on orders(cap);
 create table remedial_review as select s.id shortage,s.mat,s.day,o.ref,r.action original_action,r.source,r.available,r.eta,r.cost,r.status,
 case r.action when 'BACKUP QUOTE' then 'BACKUP' when 'RESCHEDULE' then 'RESCHEDULE' when 'TRANSFER' then 'TRANSFER' else 'SUBSTITUTE' end action
 from p3.options r join p3.shortages s on s.id=r.shortage join main.orders o using(job);
 create view gated_options as select r.*,p.decision,p.authority,p.conditions from remedial_review r join orders using(ref) join permissions p using(doc,action);
 """)
    for col in ("idle", "premium", "transfer"):
        db.execute(
            f"insert into ledger select day||plant||'{col}',day,plant,'{col.upper()}',{col},null from operational where {col}>0"
        )
    parties = {
        doc: side
        for doc, side in db.execute(
            "select doc,side from versions join agreements using(id)"
        )
    }
    # Potential costs without proven attribution never create awards.
    db.executescript("""
 create table evidence_review(ref references orders,kind,basis,reason,award,primary key(ref,kind));
 insert into evidence_review select po,'procurement',max(0,p.paise-m.paise)*p.qty,'Missing responsible PO and incremental cost approval',null from p3.replenishment join p3.purchases p using(po) join p3.materials m using(mat);
 insert into evidence_review select po,'freight',freight,'Missing incremental freight proof',null from p3.replenishment;
 insert into evidence_review select ref,'warranty',rejected,'Replacement expense and election required',null from results where rejected>0;
 create table volume_review as select id,party,'minimum_volume' kind,null minimum_units,'No signed minimum schedule' reason,null award from agreements where side='BUY';
 create table certificate_scope as select capability cap,certificate,valid_from,valid_to,status from p2.eligibility;
 create table price_schedule as select ref,cap,qty,price,list_paise,tier_bp,negotiated_bp,freight_paise from main.orders left join p2.quotes on ref=order_id where cap is not null;
 create view payment_review as select ref,doc,actor,deadline,observed,state from obligations join orders using(ref) where kind='PAYMENT';
 """)

    def claim(doc, ref, month, kind, section, opened, amount, plant):
        if not amount or opened > r.END:
            return
        key = (ref or doc + month) + "-" + kind
        db.execute(
            "insert into claims values(?,?,?,?,?,?,?,?)",
            (key, doc, ref, month, kind, section, opened, amount),
        )

        def event(i, d, status, value):
            if d <= r.END:
                db.execute(
                    "insert into events values(?,?,?,?,?,?)",
                    (key, i, d, status, value, f"SIM-{status}-{key}"),
                )

        event(0, opened, "CALCULATED", amount)
        if parties[doc] == "SALE":
            db.execute(
                "insert into ledger values(?,?,?,?,?,?)",
                (key, opened, plant, "CUSTOMER_ASSESSED", amount, ref),
            )
        wait = 1 + r.draw(key + "wait", 35)
        if wait > 30:
            event(1, r.day(opened, 31), "EXPIRED", 0)
            return
        filed = r.day(opened, wait)
        event(1, filed, "SUBMITTED", amount)
        outcome = r.draw(key, 10)
        if outcome < 4:
            event(2, r.day(filed, 3), "DISPUTED", amount)
        if outcome == 0:
            event(3, r.day(filed, 12), "DENIED", 0)
            return
        agreed = amount if outcome >= 4 else amount * 3 // 4
        event(3, r.day(filed, 12), "ACCEPTED", agreed)
        event(4, r.day(filed, 17), "SETTLED", agreed)
        event(5, r.day(filed, 20), "CREDIT_NOTE", agreed)
        paid = r.day(filed, 25)
        status = "RECOVERED" if parties[doc] == "BUY" else "PAID"
        event(6, paid, status, agreed)
        if paid <= r.END and status == "RECOVERED":
            db.execute(
                "insert into ledger values(?,?,?,?,?,?)",
                (key, paid, plant, status, agreed, ref),
            )

    for doc, ref, plant, dt, amount, bad, complete in db.execute(
        "select doc,ref,plant,assessment,assessed,rejected,completed from main.orders join results using(ref) order by ref"
    ):
        claim(doc, ref, None, "delay", "2.2", dt, amount, plant)
        if complete:
            claim(
                doc,
                ref,
                None,
                "quality",
                "3.2",
                complete,
                r.charge("quality", 50, units=bad),
                plant,
            )
    for (
        doc,
        month,
        credit,
        dt,
    ) in db.execute("""select s.doc,month,credit,max(assessment) from sla s join main.orders o using(doc) join results using(ref)
 where credit>0 and substr(deadline,1,7)=month group by 1,2"""):
        close = db.execute(
            "select date(?,'+1 month','-1 day')", (month + "-01",)
        ).fetchone()[0]
        claim(doc, None, month, "sla", "2.3", max(close, dt), credit, "PORTFOLIO")


def benchmarks(db):
    register = json.loads(INPUTS[2].read_text())["agreements"]
    prices = {
        a["po_id"]: a["original_order_value_paise"]
        for a in map(json.loads, INPUTS[3].read_text().splitlines())
    }
    for po, contract, version, due, arrival, gap, placed in db.execute(
        """select po,contract,version,b.deadline,revised_arrival,incremental_gap,order_date from p2.benchmark_links b join p3.benchmark_stress s on po=po_id and s.deadline=b.deadline order by po"""
    ):
        template = register[contract]
        if (
            version != template["version"]
            or not template["effective_from"] <= placed <= template["effective_through"]
        ):
            raise ValueError(po)
        terms = template["terms"]
        days = max(0, r.diff(arrival, due) - terms["grace_days"])
        value = None
        if po in prices or terms["penalty_type"] != "percentage_daily" or not days:
            raw, cap, _ = amount_before_and_after_cap(
                terms, days, Decimal(prices.get(po, 0)) / 100
            )
            value = r.money(min(raw, cap) * 100)
        db.execute(
            "insert into benchmark values(?,?,?,?,?,?,?,?,?)",
            (
                po,
                contract,
                version,
                due,
                arrival,
                days,
                gap,
                value,
                "PRICE_REQUIRED" if value is None else "FORECAST_NO_RELIEF",
            ),
        )


def build(out):
    before = hashes()
    for n in (2, 3):
        report = json.loads((INPUTS[n - 2].parent / "validation.json").read_text())
        expected = (
            report["sha256"][INPUTS[0].name] if n == 2 else report["database_sha256"]
        )
        if before[n - 2] != expected:
            raise ValueError("Source integrity check failed " + str(n))
    db = connect(out)
    try:
        if (
            db.execute("select source_sha256 from p3.metadata").fetchone()[0]
            != before[0]
        ):
            raise ValueError("Phase 3 source mismatch")
        db.executescript(
            (ROOT / "database/schema/phase4.sql").read_text(encoding="utf-8-sig")
        )
        db.execute(
            "insert into metadata values(?,?,?,?,?,?)", ("SYNTHETIC", r.END, *before)
        )
        for step in [register, amendments, evaluate, monthly, settle, benchmarks]:
            print(step.__name__, flush=True)
            step(db)
        print("Rendering agreements", flush=True)
        docs.render(db, out)
        db.commit()
    finally:
        db.close()
    if hashes() != before:
        raise ValueError("Source changed during build")


EXPORTS = {
    "orders": "select ref,doc,plant,item,placed,due,deadline,completed,remaining,rejected,late,charge_days,assessed,state from main.orders join results using(ref) order by ref",
    "claims": "select * from claim_status order by claim",
    "exposure": "select * from main.exposure order by day,plant",
    "agreements": "select * from agreements join versions using(id) order by doc",
    "amendments": "select * from amendments order by ref",
    "benchmark": "select * from benchmark order by po",
    "clauses": "select * from clauses join documents using(doc) order by doc,page,section",
    "permissions": "select * from gated_options order by shortage,original_action,source",
}


def audit(out, export=False):
    if __package__:
        from .validate_phase4 import validate, CHECKS
    else:
        from validate_phase4 import validate, CHECKS
    db = connect(out, True)
    try:
        sources = hashes()
        if tuple(db.execute("select * from metadata").fetchone()) != (
            "SYNTHETIC",
            r.END,
            *sources,
        ):
            raise ValueError("source mismatch")
        counts = validate(db)
        docs.verify_pages(db, out)
        report = dict(
            label="SYNTHETIC",
            status="PASS",
            cutoff=r.END,
            counts=counts,
            checks=list(CHECKS),
            inputs=dict(zip([p.name for p in INPUTS], sources)),
            database_sha256=digest(out / DB),
        )
        for name, query in {
            "outcomes": "select state,count(*) from results group by state",
            "open_by_source": "select source,count(*) from main.orders join results using(ref) where remaining>0 group by source",
            "benchmark_status": "select state,count(*) from benchmark group by state",
            "relief_status": "select decision,count(*) from relief group by decision",
            "amounts_paise": "select category,sum(amount) from ledger group by category",
            "claims_by_kind": "select kind,count(*) from claims group by kind",
            "amendment_status": "select status,count(*) from amendments group by status",
            "obligation_status": "select state,count(*) from obligations group by state",
        }.items():
            report[name] = dict(db.execute(query))
        report["sha256"] = {}
        for name, sql in EXPORTS.items():
            file = out / (name + ".csv")
            if export:
                with file.open("w", encoding="utf-8-sig", newline="") as f:
                    w = csv.writer(f)
                    cur = db.execute(sql)
                    w.writerow(["label"] + [x[0] for x in cur.description])
                    w.writerows(("SYNTHETIC", *row) for row in cur)
            report["sha256"][file.name] = digest(file)
        if export:
            (out / "validation.json").write_text(
                json.dumps(report, indent=2), encoding="utf8"
            )
        elif report != json.loads((out / "validation.json").read_text()):
            raise ValueError("saved manifest mismatch")
        return report
    finally:
        db.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    if args.verify:
        report = audit(OUT)
    else:
        with tempfile.TemporaryDirectory(dir=OUT) as temp:
            stage = Path(temp)
            build(stage)
            report = audit(stage, True)
            files = [
                *sorted((stage / "contracts").glob("*.pdf")),
                *(stage / f for f in report["sha256"]),
                stage / DB,
                stage / "validation.json",
            ]
            (OUT / "contracts").mkdir(exist_ok=True)
            backup = stage / "previous"
            moved = []
            try:
                for file in files:
                    rel = file.relative_to(stage)
                    dest = OUT / rel
                    old = backup / rel
                    if dest.exists():
                        old.parent.mkdir(exist_ok=True, parents=True)
                        os.replace(dest, old)
                    moved.append((dest, old))
                    os.replace(file, dest)
            except BaseException:
                for dest, old in reversed(moved):
                    if old.exists():
                        os.replace(old, dest)
                    else:
                        dest.unlink(missing_ok=True)
                raise
    print(report["status"], report["counts"])


if __name__ == "__main__":
    main()
