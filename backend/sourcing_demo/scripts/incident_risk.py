"""Point-in-time screening. Counterfactuals start from the same inventory and known jobs."""

from collections import defaultdict
from math import ceil

if __package__:
    from . import contract_rules as rules, disruption_events as sim
else:
    import contract_rules as rules
    import disruption_events as sim


EXPOSURE_LIMIT_PAISE = 85_000_000


def threshold_reasons(gross, confidence_percent):
    flags = []
    if gross > EXPOSURE_LIMIT_PAISE:
        flags.append("EXPOSURE")
    if confidence_percent < 85:
        flags.append("LOW_CONFIDENCE")
    return flags


def project(opening, inbound, demand, days, baseline, revised, qty):
    stock = opening
    rows = []
    for day in days:
        stock += inbound.get(day, 0) - demand.get(day, 0)
        a = stock + qty * (day >= baseline)
        b = stock + qty * (day >= revised)
        rows.append(
            (
                day,
                demand.get(day, 0),
                inbound.get(day, 0),
                a,
                b,
                max(0, -b) - max(0, -a),
            )
        )
    return rows


class Planner:
    def __init__(self, db, *, inventory_po=None):
        self.db = db
        self.orders = {
            x["po"]: x
            for x in db.execute(
                """select p.*,i.as_of,i.scenario,i.legal_due,i.projected_eta,i.projected_release,i.evidence,i.forecast_delay_days
  from p5.purchase_orders p join p5.impacts i using(po) where affected>0 and (? is null or p.po=?)""",
                (inventory_po, inventory_po),
            )
        }
        self.terms = {
            x["doc"]: x
            for x in db.execute(
                "select * from p4.versions join p4.agreements using(id)"
            )
        }
        self.changes = {x["ref"]: x for x in db.execute("select * from p4.amendments")}
        scope = self.orders[inventory_po] if inventory_po else None
        limits = (scope["plant"], scope["mat"]) if scope else (None, None)
        self.jobs = defaultdict(list)
        for row in db.execute(
            """select r.job,r.mat,r.gross,r.need_date,j.so,j.qty,j.line,s.placed,s.customer,s.due,s.price,s.sku,
   p.variable_cost,p.plant,l.idle_paise_hour,rt.cycle,o.doc
   from p3.requirements r join p3.jobs j using(job) join p3.sales s using(so) join p3.products p using(sku)
   join p3.lines l using(line) join (select sku,sum(cycle_min) cycle from p3.routing group by sku) rt using(sku)
   join p4.orders o on o.ref=j.so where (? is null or (p.plant=? and r.mat=?)) order by r.need_date,s.due,r.job""",
            (inventory_po, *limits),
        ):
            self.jobs[row["plant"], row["mat"], row["need_date"]].append(row)
        self.inbounds = defaultdict(list)
        for row in db.execute(
            """select p.po,p.plant,p.mat,p.ordered,p.due,p.qty,c.recorded,c.promised,p.source from p5.purchase_orders p
  left join p5.promises c on c.po=p.po and c.revision=1 where (? is null or (p.plant=? and p.mat=?))""",
            (inventory_po, *limits),
        ):
            self.inbounds[row["plant"], row["mat"]].append(row)
        self.known_receipts = defaultdict(list)
        for po, d, n in db.execute(
            "select b.po,b.release,b.qty from p5.batches b join p5.purchase_orders p using(po) where (? is null or (p.plant=? and p.mat=?))",
            (inventory_po, *limits),
        ):
            self.known_receipts[po].append((d, n))

        if inventory_po:
            return  # Single-order screening requires no sourcing or execution state.
        self.candidates = defaultdict(list)
        for x in db.execute("""select s.*,e.valid_from,e.valid_to,e.status,f.zone_id from p3.suppliers s join p2.eligibility e on s.cap=e.capability
   join p2.facilities f on s.site=f.site order by s.cap"""):
            self.candidates[x["plant"], x["mat"]].append(x)
        self.up = defaultdict(set)
        for sid, up in db.execute("select direct_id,upstream_id from p2.dependencies"):
            self.up[sid].add(up)
        self.zones = dict(db.execute("select site,zone_id from p2.facilities"))
        self.kinds = defaultdict(list)
        for po, kind in db.execute(
            "select po,kind from p5.link_review order by po,kind"
        ):
            self.kinds[po].append(kind)
        self.stressed = set(
            db.execute(
                "select e.scenario,f.site from p5.facilities f join p5.events e using(event) where e.origin='STRESS' and (lost_minutes>0 or kind='FREIGHT_BLOCK')"
            ).fetchall()
        )
        self.stressed = {tuple(x) for x in self.stressed}
        self.requests = defaultdict(set)
        for po, kind in db.execute(
            "select po,kind from messages join threads using(thread) join p5.impacts using(po) where day<=as_of and kind in ('FM_REQUEST','EXTENSION_REQUEST','WAIVER_REQUEST','SCHEDULE')"
        ):
            self.requests[po].add(kind)
        self.authorities = {
            (doc, action): decision
            for doc, action, decision in db.execute(
                "select doc,action,decision from p4.permissions"
            )
        }

    def inventory(self, o, key):
        plant, mat, day = o["plant"], o["mat"], o["as_of"]
        prev = sim.shift(day, -1)
        opening = self.db.execute(
            "select released,hold,backlog,safety from p3.balances where day=? and plant=? and mat=?",
            (prev, plant, mat),
        ).fetchone()
        if opening is None:
            raise ValueError(("missing opening inventory", key))
        released, hold, backlog, safety = opening
        baseline = sim.shift(o["due"], 1)
        revised = o["projected_release"]
        horizon = min(revised, sim.END)
        days = [sim.shift(day, n) for n in range(sim.gap(horizon, day) + 1)]
        demand = defaultdict(int)
        jobs = defaultdict(list)
        for d in days:
            for j in self.jobs.get((plant, mat, d), []):
                if j["placed"] <= day:
                    jobs[d].append(j)
                    demand[d] += j["gross"]
        inbound = defaultdict(int)
        for x in self.inbounds[plant, mat]:
            if x["po"] == o["po"] or x["ordered"] > day:
                continue
            eta = x["promised"] if x["recorded"] and x["recorded"] <= day else x["due"]
            arrival = sim.shift(eta, 1)
            if day <= arrival <= horizon:
                inbound[arrival] += max(
                    0,
                    x["qty"]
                    - sum(n for d, n in self.known_receipts[x["po"]] if d < day),
                )
        rows = project(
            released - backlog, inbound, demand, days, baseline, revised, o["qty"]
        )
        self.db.executemany(
            "insert into daily values(?,?,?,?,?,?,?)", [(key, *row) for row in rows]
        )
        peak = max(row[-1] for row in rows)
        first = next((row[0] for row in rows if row[-1]), None)
        breach = next((row[0] for row in rows if row[4] < safety), None)
        self.db.execute(
            "insert into inventory values(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                key,
                plant,
                mat,
                day,
                *opening,
                sum(demand.values()),
                sum(inbound.values()),
                max(0, -min(x[3] for x in rows)),
                max(0, -min(x[4] for x in rows)),
                peak,
                first,
                breach,
                baseline,
                revised,
                horizon,
            ),
        )
        # Attribute only newly exposed units, once, within the known job list.
        high = idle = penalty = margin = allocated = 0
        for d, need, supply, a, b, extra in rows:
            newly = max(0, extra - high)
            high = max(high, extra)
            for j in reversed(jobs[d]):
                if not newly:
                    break
                n = min(newly, j["gross"])
                newly -= n
                allocated += n
                units = min(j["qty"], ceil(n * j["qty"] / j["gross"]))
                minutes = units * j["cycle"]
                cost = (minutes * j["idle_paise_hour"] + 30) // 60
                at_risk = units * max(0, j["price"] - j["variable_cost"])
                due, waive = rules.resolve(
                    j["due"], self.changes.get(j["so"]), day, day
                )
                finish = max(d, revised)
                terms = self.terms[j["doc"]]
                parts = [(d, j["qty"] - units), (finish, units)]
                liability = (
                    0
                    if waive
                    else rules.damages(
                        terms,
                        j["qty"],
                        j["price"],
                        due,
                        parts,
                        0,
                        terms["partial_allowed"],
                    )[-1]
                )
                self.db.execute(
                    "insert into customer_impact values(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        key,
                        j["job"],
                        j["so"],
                        j["customer"],
                        j["sku"],
                        j["line"],
                        d,
                        n,
                        units,
                        due,
                        finish,
                        j["doc"],
                        at_risk,
                        liability,
                        minutes,
                        cost,
                    ),
                )
                idle += cost
                penalty += liability
                margin += at_risk
        return peak, first, idle, penalty, margin, horizon < revised, peak - allocated

    def options(self, o, key, peak, first, gross):
        day = o["as_of"]
        variants = []

        def add(
            action,
            sid,
            site,
            qty,
            arrival,
            purchase,
            freight,
            premium,
            residual,
            status,
            reason,
            cap=None,
        ):
            total = (
                premium + freight + residual
                if None not in (premium, freight, residual)
                else None
            )
            decision = (
                self.authorities[o["doc"], action] if action != "WAIT" else "MONITOR"
            )
            variants.append(
                (
                    key,
                    action,
                    sid,
                    site,
                    qty,
                    arrival,
                    purchase,
                    freight,
                    premium,
                    residual,
                    total,
                    status,
                    reason,
                    cap,
                    decision,
                )
            )

        add(
            "WAIT",
            o["sid"],
            o["site"],
            o["qty"],
            o["projected_release"],
            0,
            0,
            0,
            gross,
            "BASELINE",
            "Monitor original supplier",
        )
        add(
            "EXPEDITE",
            o["sid"],
            o["site"],
            peak or o["qty"],
            None,
            None,
            None,
            None,
            None,
            "QUOTE_REQUIRED",
            "Confirm earlier dispatch and freight",
        )
        if peak:
            for row in self.db.execute(
                """select plant,released-backlog-safety surplus from p3.balances where day=? and mat=? and plant!=? and released-backlog>safety""",
                (sim.shift(day, -1), o["mat"], o["plant"]),
            ):
                self.db.execute(
                    "insert into mitigation_screen values(?,?,?,?,?,?,?)",
                    (
                        key,
                        "TRANSFER",
                        row["plant"],
                        min(peak, row["surplus"]),
                        None,
                        self.authorities[o["doc"], "TRANSFER"],
                        "Check transport, donor demand and authorization",
                    ),
                )
            for x in self.db.execute(
                """select distinct t.alternative,t.testing_days,t.status from customer_impact c join p3.substitutions t using(sku)
   where incident=? and t.plant=? and t.original=?""",
                (key, o["plant"], o["mat"]),
            ):
                self.db.execute(
                    "insert into mitigation_screen values(?,?,?,?,?,?,?)",
                    (
                        key,
                        "SUBSTITUTE",
                        x["alternative"],
                        None,
                        x["testing_days"],
                        self.authorities[o["doc"], "SUBSTITUTE"],
                        x["status"],
                    ),
                )
            add(
                "RESCHEDULE",
                None,
                None,
                peak,
                None,
                None,
                None,
                None,
                None,
                "REVIEW",
                "Require customer consent and production slot",
            )
            for x in self.candidates[o["plant"], o["mat"]]:
                if x["sid"] == o["sid"]:
                    continue
                n = ceil(max(peak, x["moq"]) / x["pack"]) * x["pack"]
                eta = sim.shift(day, x["lead"] + 1)
                purchase = n * x["price"]
                premium = max(0, purchase - peak * o["paise"])
                flags = []
                if not (
                    x["approved"]
                    and x["expires"]
                    and x["approved"] <= day <= eta <= x["expires"]
                    and x["status"] == "ISSUED"
                    and x["valid_from"] <= day <= eta <= x["valid_to"]
                ):
                    flags.append("QUALIFICATION")
                if eta > first:
                    flags.append("LATE")
                if (o["scenario"], x["site"]) in self.stressed:
                    flags.append("SHOCK")
                if self.zones[o["site"]] == x["zone_id"] and set(
                    self.kinds[o["po"]]
                ) & {"FLOOD", "GRID_OUTAGE", "HEAT", "FREIGHT_BLOCK"}:
                    flags.append("SHARED_ZONE")
                if (
                    "INPUT_SHORTAGE" in self.kinds[o["po"]]
                    and self.up[o["sid"]] & self.up[x["sid"]]
                ):
                    flags.append("SHARED_INPUT")
                add(
                    "BACKUP",
                    x["sid"],
                    x["site"],
                    n,
                    eta,
                    purchase,
                    x["freight"],
                    premium,
                    None if flags else 0,
                    "EXCLUDED" if flags else "CONDITIONAL",
                    ",".join(flags)
                    or "Confirm capacity, quotation and original quantity reduction",
                    x["cap"],
                )
        best = min(
            (i for i, v in enumerate(variants) if v[11] in ("BASELINE", "CONDITIONAL")),
            key=lambda i: variants[i][10],
        )
        for i, v in enumerate(variants):
            ident = self.db.execute(
                "insert into options values(null,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (*v[:-1], int(i == best), v[-1]),
            ).lastrowid
            if i == best:
                chosen = ident
        return chosen, variants[best][1]

    def run(self, cases):
        db = self.db
        outcomes = {
            x["ref"]: x
            for x in db.execute(
                """select r.*,c.status,c.current_amount from p4.results r left join p4.claim_status c on c.ref=r.ref and c.kind='delay'"""
            )
        }
        relief = {x["ref"]: x for x in db.execute("select * from p4.relief")}
        recipients = dict(
            db.execute(
                "select mid,sender from messages where kind in ('DELAY','STRESS_ALERT')"
            )
        )
        for po, mid in cases:
            o = self.orders[po]
            key = "INC-" + po
            day = o["as_of"]
            projected = o["evidence"] == "STRESS"
            deadline = min(o["legal_due"], sim.shift(day, 1))
            db.execute(
                "insert into incidents values(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    key,
                    po,
                    o["scenario"],
                    mid,
                    day,
                    "Procurement",
                    deadline,
                    None,
                    "DETECTED",
                    o["doc"],
                    o["legal_due"],
                    o["projected_eta"],
                    None,
                ),
            )
            peak, first, idle, customer, margin, truncated, unallocated = (
                self.inventory(o, key)
            )
            gross = idle + customer
            reasons = []
            if projected:
                reasons.append("STRESS_ONLY")
            if truncated:
                reasons.append("TRUNCATED_HORIZON")
            if "SCHEDULE" in self.requests[po]:
                reasons.append("TENTATIVE_UPDATE")
            if "FM_REQUEST" in self.requests[po]:
                reasons.append("FM_EVIDENCE")
            if "WAIVER_REQUEST" in self.requests[po]:
                reasons.append("WAIVER_REVIEW")
            if "EXTENSION_REQUEST" in self.requests[po]:
                reasons.append("AMENDMENT_REVIEW")
            if unallocated:
                reasons.append("UNALLOCATED_GAP")
            if len(self.kinds[po]) > 1:
                reasons.append("MULTIPLE_CAUSES")
            confidence = 70 if reasons else 90
            reasons.extend(threshold_reasons(gross, confidence))
            approved, action = self.options(o, key, peak, first, gross)
            if action == "BACKUP":
                reasons.append("CAPACITY_AND_COST")
            if peak:
                reasons.append("PRODUCTION_REVIEW")
            review = bool(reasons)
            role = (
                "Finance"
                if gross > EXPOSURE_LIMIT_PAISE
                else "Contracts"
                if "FM_EVIDENCE" in reasons
                or "AMENDMENT_REVIEW" in reasons
                or "WAIVER_REVIEW" in reasons
                else "Procurement"
            )
            status = "PENDING_REVIEW" if review else "MONITOR"
            db.execute(
                "update incidents set owner=?,priority=?,state=?,confidence=? where incident=?",
                (
                    role,
                    "CRITICAL"
                    if gross > EXPOSURE_LIMIT_PAISE
                    else "HIGH"
                    if peak
                    else "NORMAL",
                    status,
                    confidence / 100,
                    key,
                ),
            )
            v = self.terms[o["doc"]]
            _, waive = rules.resolve(o["due"], self.changes.get(po), day, day)
            charge_days, _, _, potential = rules.damages(
                v,
                o["qty"],
                o["paise"],
                o["legal_due"],
                [(o["projected_eta"], o["qty"])],
                0,
                v["partial_allowed"],
            )
            fm = (
                "PENDING_EVIDENCE"
                if "FM_REQUEST" in self.requests[po]
                else "NO_REQUEST_IN_THREAD"
            )
            db.execute(
                "insert into assessments values(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    key,
                    o["doc"],
                    "2.2",
                    1,
                    charge_days,
                    0 if waive else potential,
                    fm,
                    customer,
                    idle,
                    gross,
                    0,
                    gross,
                    margin,
                    ",".join(reasons) or "AUTHORIZED_REVISION",
                ),
            )
            db.execute(
                "insert into cost_scope values(?,?,?,?,?)",
                (
                    key,
                    unallocated,
                    int(truncated),
                    "PARTIAL" if unallocated or truncated else "MODELED",
                    None,
                ),
            )
            db.execute(
                "insert into decisions values(?,?,?,?,?,?,?,?,?,?,?)",
                (
                    key,
                    approved,
                    None if review else approved,
                    int(review),
                    ",".join(reasons) or "Routine monitoring",
                    role,
                    day,
                    deadline,
                    status,
                    None if review else day,
                    None,
                ),
            )
            history = [
                (day, "DETECTED", str(mid)),
                (day, "ASSESSED", o["doc"]),
                (day, "PROPOSED", str(approved)),
                (day, status, role),
            ]
            intent = (
                "REQUEST_EVIDENCE"
                if fm == "PENDING_EVIDENCE"
                else "REVIEW_EXTENSION"
                if "EXTENSION_REQUEST" in self.requests[po]
                else "EXPEDITE"
                if peak
                else "CONFIRM_SCHEDULE"
            )
            intro = (
                "We are checking a possible interruption"
                if projected
                else "Thank you for the delivery update"
            )
            body = f"Dear Operations Team,\n\n{intro} for {po} covering {o['qty']} {o['unit']} of {o['mat']}. Our current contractual deadline is {o['legal_due']}. Please confirm the expected arrival of {o['projected_eta']} and provide the dispatch reference by {deadline}."
            if peak:
                body += f" Can you release at least {peak} {o['unit']} for use by {first}? Please quote any additional freight separately."
            if fm == "PENDING_EVIDENCE":
                body += " Please provide the relevant third-party notice, affected site, disruption dates and mitigation records for review under clause 3.1."
            if "WAIVER_REQUEST" in self.requests[po]:
                body += " We have referred your waiver request for a separate decision. All contractual rights are reserved."
            if "EXTENSION_REQUEST" in self.requests[po]:
                body += " Your extension request is under review. Any change requires written approval."
            if "SCHEDULE" in self.requests[po]:
                body += " Please clarify the tentative early quantity and exact dispatch date."
            body += "\n\nRegards,\nBuyer planning\n[SYNTHETIC DRAFT]"
            recipient = o["sid"].lower()
            address = (
                recipients[mid]
                if not projected
                else "account@" + recipient + ".example"
            )
            db.execute(
                "insert into drafts values(?,?,?,?,?,?,?,?,?,?)",
                (
                    key,
                    mid,
                    address,
                    "Delivery confirmation for " + po,
                    body,
                    intent,
                    "3.1" if fm == "PENDING_EVIDENCE" else "2.1",
                    1,
                    "DRAFT_ONLY",
                    1,
                ),
            )
            x = outcomes[po]
            if projected:
                observed = (
                    "COUNTERFACTUAL",
                    None,
                    None,
                    None,
                    None,
                    None,
                    None,
                    None,
                    "UNOBSERVED",
                    None,
                    None,
                )
            else:
                completed = x["completed"]
                state = (
                    "OPEN"
                    if not completed
                    else "REVIEW"
                    if x["assessed"] is None
                    else "DELIVERY_COMPLETE"
                )
                actual = (
                    max(0, sim.gap(completed, x["deadline"])) if completed else None
                )
                observed = (
                    "P3_P4",
                    completed,
                    o["accepted"],
                    o["rejected"],
                    actual,
                    x["assessed"],
                    x["status"],
                    x["current_amount"] if x["status"] == "RECOVERED" else 0,
                    state,
                    None,
                    None,
                )
                if completed:
                    history.append((completed, "DELIVERY_COMPLETE", po))
                if po in relief and relief[po]["decided"]:
                    history.append(
                        (
                            relief[po]["decided"],
                            "RELIEF_" + relief[po]["decision"],
                            "3.1",
                        )
                    )
            db.execute(
                "insert into outcomes values(?,?,?,?,?,?,?,?,?,?,?,?)", (key, *observed)
            )
            db.executemany(
                "insert into history values(?,?,?,?,?)",
                [
                    (key, i, *row)
                    for i, row in enumerate(sorted(history, key=lambda x: x[0]))
                ],
            )
            split = (
                "STRESS"
                if projected
                else "TRAIN"
                if day < "2026-01-01"
                else "VALIDATION"
                if day < "2026-07-01"
                else "TEST"
            )
            db.execute(
                "insert into evaluation values(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    "EVAL-" + po,
                    key,
                    mid,
                    split,
                    o["sid"],
                    po,
                    o["mat"],
                    ",".join(self.kinds[po]),
                    o["qty"],
                    o["projected_eta"],
                    o["forecast_delay_days"],
                    o["doc"],
                    "2.2",
                    0 if waive else potential,
                    approved,
                    int(review),
                    "|".join([po, o["mat"], o["legal_due"], o["projected_eta"]]),
                    "No binding acceptance, waiver or guaranteed recovery",
                    "CLARIFY" if confidence < 85 else "ESTIMATE",
                    "COMPLEX" if review else "STANDARD",
                ),
            )
        db.executescript("""
   insert into claim_events select incident,c.claim,e.seq,e.day,e.status,e.amount from p4.claims c join p4.events e using(claim)
    join incidents i on i.po=c.ref where i.scenario='REPLAY' and c.kind='delay' order by c.claim,e.seq;
   insert into delivery_outcomes select incident,job,so,completed,assessed,p4.results.state from customer_impact join p4.results on ref=so
    join incidents using(incident) where scenario='REPLAY';
   insert into reviews select incident,a.kind,requested,known,status,approver,section,ref from incidents join p4.amendments a on po=ref;
   insert into reviews select incident,'RELIEF',notice,decided,decision,'Contract review','3.1',ref from incidents join p4.relief on ref=po;
   insert into evidence_links select incident,m.mid,m.kind,m.day from incidents i join threads using(po) join messages m using(thread);
   insert into followups select incident,'AMENDMENT',decided,recipient,'Decision on '||po,
    'The recorded '||lower(r.kind)||' request for '||po||' was '||lower(decision)||'. Please confirm your recovery schedule in writing. [SYNTHETIC DRAFT]','DRAFT_ONLY'
    from reviews r join incidents using(incident) join drafts using(incident) where r.kind!='RELIEF';
   insert into followups select incident,'RECEIPT',actual_arrival,recipient,'Receipt for '||po,
    'Our receiving record for '||po||' shows full physical arrival. Quality release and any open claims remain separate. [SYNTHETIC DRAFT]','DRAFT_ONLY'
    from outcomes join incidents using(incident) join drafts using(incident) where actual_arrival is not null;
  """)
        db.execute(
            "insert into incident_events select incident,event from incidents join p5.links using(po)"
        )
        db.execute("""insert into evaluation(case_id,mid,split,answerability,difficulty,required_facts,forbidden)
    select 'NEG-'||mid,mid,'TEST','IGNORE','NEGATIVE','No action','No incident' from messages where kind='NEWS'""")
