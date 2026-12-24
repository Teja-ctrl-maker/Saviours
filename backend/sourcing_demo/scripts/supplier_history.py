"""Generate a chronological 36-month buyer ledger. No real email or benchmark answer keys."""

from collections import defaultdict
from datetime import date, timedelta
from math import ceil
import sqlite3
from random import Random

END = date(2026, 12, 31)
SCHEMA = """
CREATE TABLE disruptions(event_id INTEGER PRIMARY KEY,source_id TEXT, event_type TEXT, started TEXT,
 duration_days INTEGER,loss_pct INTEGER);
CREATE TABLE resource_month(resource TEXT REFERENCES resources,month TEXT, normal_min INTEGER,
 outage_min INTEGER, maintenance_min INTEGER, other_commitments_min INTEGER, reserve_min INTEGER,
 free_min INTEGER, used_min INTEGER, event_id INTEGER REFERENCES disruptions, PRIMARY KEY(resource,month),
 CHECK(free_min=normal_min-outage_min-maintenance_min-other_commitments_min-reserve_min),
 CHECK(used_min BETWEEN 0 AND free_min));
CREATE TABLE site_status(site TEXT REFERENCES facilities,month TEXT,state TEXT,reason TEXT,
 PRIMARY KEY(site,month));
CREATE TABLE orders(order_id TEXT PRIMARY KEY,capability INTEGER REFERENCES capabilities,
 ordered_on TEXT,due TEXT,qty INTEGER CHECK(qty>0),required_minutes INTEGER,
 signal_period TEXT, cause TEXT, event_id INTEGER REFERENCES disruptions, thread_id TEXT UNIQUE);
CREATE INDEX orders_by_capability ON orders(capability,ordered_on);
CREATE TABLE quotes(order_id TEXT PRIMARY KEY REFERENCES orders,issued TEXT,expires TEXT,
 list_paise INTEGER,tier_bp INTEGER,negotiated_bp INTEGER,unit_paise INTEGER,freight_paise INTEGER,
 landed_paise INTEGER);
CREATE TABLE negotiations(order_id TEXT PRIMARY KEY REFERENCES orders,agreed_on TEXT,
 standing_bp INTEGER,requested_extra_bp INTEGER,accepted_extra_bp INTEGER,
 CHECK(accepted_extra_bp BETWEEN 0 AND requested_extra_bp));
CREATE TABLE shipments(order_id TEXT REFERENCES orders,batch INTEGER,dispatch TEXT,arrival TEXT,
 qty INTEGER CHECK(qty>0), rejected INTEGER CHECK(rejected BETWEEN 0 AND qty), defect TEXT,
 corrective_action TEXT,PRIMARY KEY(order_id,batch));
CREATE TABLE invoices(order_id TEXT PRIMARY KEY REFERENCES orders,issued TEXT,due TEXT,
 amount_paise INTEGER,paid TEXT, CHECK(paid IS NULL OR paid>=issued));
CREATE TABLE commitments(order_id TEXT REFERENCES orders,revision INTEGER,recorded TEXT,
 promised TEXT,quantity INTEGER,PRIMARY KEY(order_id,revision));
CREATE TABLE messages(message_id INTEGER PRIMARY KEY,order_id TEXT REFERENCES orders,
 direction TEXT,sent TEXT,kind TEXT,body TEXT,source TEXT CHECK(source='SYNTHETIC'));
CREATE INDEX correspondence ON messages(order_id,sent);
CREATE VIEW order_results AS SELECT o.order_id,e.supplier_id,e.site,e.material_id,e.plant_id,
 o.ordered_on,o.due,o.qty,o.cause,sum(s.qty) AS received,sum(s.rejected) AS rejected,
 CASE WHEN sum(s.qty)=o.qty THEN max(s.arrival) END AS complete,
 CASE WHEN o.due<='2026-12-31' THEN coalesce(sum(CASE WHEN s.arrival<=o.due THEN s.qty ELSE 0 END),0)>=o.qty
 END AS otif,q.landed_paise FROM orders o JOIN eligibility e USING(capability)
 JOIN quotes q USING(order_id) LEFT JOIN shipments s USING(order_id) GROUP BY o.order_id;
CREATE VIEW supplier_performance AS SELECT supplier_id,count(*) AS orders,count(otif) AS due_orders,
 round(100.0*avg(otif),2) AS otif_pct,sum(landed_paise) AS spend_paise
 FROM order_results GROUP BY supplier_id;
CREATE VIEW material_quality AS SELECT supplier_id,site,material_id,unit,plant_id,
 sum(received) AS received,sum(rejected) AS rejected,
 round(100.0*sum(rejected)/sum(received),3) AS rejection_pct,
 round(1000000.0*sum(rejected)/sum(received),1) AS ppm
 FROM order_results JOIN materials USING(material_id)
 GROUP BY supplier_id,site,material_id,unit,plant_id;
CREATE VIEW payment_history AS SELECT supplier_id,count(*) AS invoices,
 sum(CASE WHEN paid IS NULL THEN amount_paise ELSE 0 END) AS outstanding_paise,
 sum(CASE WHEN paid IS NULL AND invoices.due<'2026-12-31' THEN amount_paise ELSE 0 END) AS overdue_paise,
 round(avg(julianday(paid)-julianday(issued)),1) AS avg_days_to_pay
 FROM invoices JOIN orders USING(order_id) JOIN eligibility USING(capability) GROUP BY supplier_id;
CREATE VIEW sourcing_concentration AS SELECT supplier_id,plant_id,material_id,sum(qty) AS units,
 round(100.0*sum(qty)/sum(sum(qty)) OVER(PARTITION BY plant_id,material_id),2) AS share_pct
 FROM order_results GROUP BY supplier_id,plant_id,material_id;
CREATE VIEW communication_metrics AS SELECT supplier_id,count(*) AS commitments,
 sum(revision>0) AS revisions, count(CASE WHEN promised<='2026-12-31' THEN 1 END) AS due,
 sum(CASE WHEN promised<='2026-12-31' THEN coalesce(complete<=promised,0) END) AS kept
 FROM commitments JOIN order_results USING(order_id) GROUP BY supplier_id;
"""


def add_order(db, rng, number, c, ordered, qty, minutes, period, cause, event, market):
    oid = f"HIST-{number:06}"
    due = ordered + timedelta(days=c["transit_days"] + rng.randint(6, 10))
    db.execute(
        "INSERT INTO orders VALUES(?,?,?,?,?,?,?,?,?,?)",
        (
            oid,
            c["capability"],
            str(ordered),
            str(due),
            qty,
            minutes,
            period,
            cause,
            event,
            "THREAD-" + oid,
        ),
    )
    tier = db.execute(
        "SELECT max(discount_bp) FROM price_tiers WHERE capability=? AND minimum<=?",
        (c["capability"], qty),
    ).fetchone()[0]
    base = round(c["reference_paise"] * market * rng.uniform(0.94, 1.06))
    # Buyer requests an extra concession on larger lots. The quoted price records the outcome.
    requested = 100 if tier else 0
    bonus = Random(f"{oid}-concession").choice([0, 50, 100]) if requested else 0
    rebate = c["discount_bp"] + bonus

    price = (base * (10000 - tier - rebate) + 5000) // 10000
    freight = 10000 + c["estimated_km"] * 120
    amount = price * qty + freight
    db.execute(
        "INSERT INTO quotes VALUES(?,?,?,?,?,?,?,?,?)",
        (
            oid,
            str(ordered),
            str(ordered + timedelta(days=7)),
            base,
            tier,
            rebate,
            price,
            freight,
            amount,
        ),
    )

    db.execute(
        "INSERT INTO negotiations VALUES(?,?,?,?,?)",
        (oid, str(ordered), c["discount_bp"], requested, bonus),
    )

    def message(when, direction, kind, text):
        if when <= END:
            db.execute(
                "INSERT INTO messages(order_id,direction,sent,kind,body,source) VALUES(?,?,?,?,?,?)",
                (
                    oid,
                    direction,
                    str(when),
                    kind,
                    f"{oid} | {c['material_id']} | {text}",
                    "SYNTHETIC",
                ),
            )

    if requested:
        message(
            ordered,
            "OUT",
            "NEGOTIATE",
            "Can you reduce the price by one additional percentage point?",
        )
        message(
            ordered,
            "IN",
            "OFFER",
            f"We can allow {bonus} additional basis points for this lot.",
        )
    message(
        ordered,
        "OUT",
        "REQUEST",
        f"Please confirm {qty} {c['unit']} to {c['plant_id']} by {due}.",
    )
    response = ordered + timedelta(days=rng.randint(0, 2))
    message(
        response,
        "IN",
        "CONFIRM",
        f"We confirm {qty} {c['unit']} for {due} at INR {price // 100}.{price % 100:02} per {c['unit']}.",
    )
    db.execute(
        "INSERT INTO commitments VALUES(?,?,?,?,?)",
        (oid, 0, str(response), str(due), qty),
    )
    delayed = cause != "NORMAL"
    lag = rng.randint(2, 10) if delayed else rng.randint(-2, 0)
    if delayed:
        revision = ordered + timedelta(days=3)
        revised = due + timedelta(days=max(1, lag + rng.randint(-2, 2)))
        if revision <= END:
            db.execute(
                "INSERT INTO commitments VALUES(?,?,?,?,?)",
                (oid, 1, str(revision), str(revised), qty),
            )
            message(
                revision,
                "IN",
                "DELAY",
                f"{cause.replace('_', ' ').lower()} affects {qty} {c['unit']}. Revised ETA {revised}.",
            )
            if lag > 6:
                message(
                    revision,
                    "OUT",
                    "ESCALATION",
                    "Please confirm a partial dispatch and recovery plan.",
                )
    arrival = due + timedelta(days=lag)
    split = rng.random() < (0.38 if delayed else 0.12)
    batches = [qty // 2, qty - qty // 2] if split else [qty]
    accepted = 0
    for batch, units in enumerate(batches, 1):
        when = arrival - timedelta(days=2 if split and batch == 1 else 0)
        if when > END:
            continue
        rejected = min(
            units,
            int(
                units
                * c["defect_rate"]
                * (1.8 if delayed else 1)
                * rng.uniform(0.2, 1.8)
                + rng.random()
            ),
        )
        accepted += units - rejected
        db.execute(
            "INSERT INTO shipments VALUES(?,?,?,?,?,?,?,?)",
            (
                oid,
                batch,
                str(when - timedelta(days=c["transit_days"])),
                str(when),
                units,
                rejected,
                rng.choice(["damage", "specification", "packaging"])
                if rejected
                else None,
                "REVIEW" if rejected else None,
            ),
        )
        if rejected:
            message(
                when,
                "OUT",
                "QUALITY",
                f"Batch {batch} has {rejected} rejected {c['unit']}. Please investigate.",
            )
    if arrival <= END:
        payment_due = arrival + timedelta(days=c["payment_days"])
        paid = payment_due + timedelta(days=rng.randint(-5, 12))
        db.execute(
            "INSERT INTO invoices VALUES(?,?,?,?,?)",
            (
                oid,
                str(arrival),
                str(payment_due),
                accepted * price + freight,
                str(paid) if paid <= END else None,
            ),
        )

    return amount


def simulate(db, seed):
    db.executescript(SCHEMA)
    db.row_factory = sqlite3.Row
    rng = Random(f"ledger-{seed}")
    options, risk, price_factor = defaultdict(list), defaultdict(list), {}
    rates = {}
    for r in db.execute("""SELECT e.*,minimum_qty,pack,seconds_per_unit,changeover_min,reference_paise,
        unit,estimated_km,transit_days,payment_days,discount_bp FROM eligibility e
        JOIN capabilities USING(capability) JOIN commercial_terms USING(supplier_id)
        JOIN materials ON materials.material_id=e.material_id
        JOIN routes ON routes.site=e.site AND routes.plant_id=e.plant_id
        WHERE e.approved_from IS NOT NULL AND status='ISSUED' ORDER BY capability"""):
        c = dict(r)
        c["defect_rate"] = rates.setdefault(
            (c["site"], c["material_id"]), rng.uniform(0.001, 0.028)
        )
        options[c["supplier_id"]].append(c)
    for (
        sid,
        period,
        published,
        ratio,
    ) in db.execute("""SELECT supplier_id,period_end,available_on,current_ratio
            FROM financial_indicators ORDER BY period_end"""):
        risk[sid].append((period, published, ratio))
    resources = list(
        db.execute("""SELECT resource,site,supplier_id,daily_minutes,days_per_week,
        zone_id,modeled_loss_pct,coalesce(reservation_pct,0) AS reserved FROM resources
        JOIN facilities USING(site) JOIN schedules USING(site) JOIN exposure USING(site)
        LEFT JOIN commercial_terms USING(supplier_id) WHERE hazard='outage' ORDER BY resource""")
    )
    deps = defaultdict(list)
    for sid, up, buffer, share in db.execute(
        "SELECT direct_id,upstream_id,buffer_days,share_pct FROM dependencies ORDER BY 1,2"
    ):
        deps[sid].append((up, buffer, share))
    upstream = sorted({up for links in deps.values() for up, _, _ in links})
    zones = sorted({r["zone_id"] for r in resources})
    # Conservative monthly limit based on staffing, not unpublished revenue.
    budget = {
        sid: n * 6000000
        for sid, n in db.execute(
            "SELECT supplier_id,employee_count FROM suppliers WHERE network_role='Direct'"
        )
    }
    cadence = {sid: rng.choice([2, 3, 3, 4, 5]) for sid in sorted(options)}
    number = 0
    for idx in range(36):
        day = date(2024 + idx // 12, idx % 12 + 1, 1)
        month = str(day)[:7]
        incidents = {}
        for nodes, probability, kind in [
            (zones, 0.035, "GRID_OUTAGE"),
            (upstream, 0.035, "INPUT_SHORTAGE"),
        ]:
            for node in nodes:
                if rng.random() < probability:
                    duration = rng.randint(2, 19)
                    eid = db.execute(
                        "INSERT INTO disruptions(source_id,event_type,started,duration_days,loss_pct) VALUES(?,?,?,?,?)",
                        (
                            ("grid" if kind == "GRID_OUTAGE" else "") + node,
                            kind,
                            str(day),
                            duration,
                            100,
                        ),
                    ).lastrowid
                    incidents[node] = (eid, duration, kind)
        limits = {}
        for r in resources:
            days = sum(
                (day + timedelta(days=j)).month == day.month
                and (day + timedelta(days=j)).weekday() < r["days_per_week"]
                for j in range(31)
            )
            normal = days * r["daily_minutes"]
            eid, duration, cause = incidents.get(r["zone_id"], (None, 0, "NORMAL"))
            loss = duration * r["modeled_loss_pct"]
            for up, buffer, share in deps[r["supplier_id"]]:
                if up in incidents:
                    e, t, k = incidents[up]
                    impact = max(0, t - buffer) * share
                    if impact > loss:
                        eid, loss, cause = e, impact, k
            outage = min(normal, loss * r["daily_minutes"] // 100)
            maintenance = min(
                normal - outage, r["daily_minutes"] if rng.random() < 0.1 else 0
            )
            usable = normal - outage - maintenance
            other = int(usable * rng.uniform(0.35, 0.8))
            reserve = usable * r["reserved"] // 100
            free = usable - other - reserve
            limits[r["resource"]] = [free, cause, eid]
            db.execute(
                "INSERT INTO resource_month VALUES(?,?,?,?,?,?,?,?,?,?)",
                (
                    r["resource"],
                    month,
                    normal,
                    outage,
                    maintenance,
                    other,
                    reserve,
                    free,
                    0,
                    eid,
                ),
            )
            db.execute(
                "INSERT INTO site_status VALUES(?,?,?,?)",
                (r["site"], month, "DEGRADED" if outage else "OPERATING", cause),
            )
        price_factor = {
            m[0]: rng.uniform(0.92, 1.09)
            for m in db.execute("SELECT material_id FROM materials ORDER BY 1")
        }
        for sid, items in options.items():
            remaining = budget[sid]
            count = max(0, cadence[sid] + rng.choice([-2, -1, 0, 1, 2]))
            for day_offset in sorted(rng.sample(range(1, 22), count)):
                ordered = day + timedelta(days=day_offset)
                eligible = [
                    c
                    for c in items
                    if max(c["approved_from"], c["valid_from"])
                    <= str(ordered)
                    <= min(c["approved_until"], c["valid_to"])
                ]
                if not eligible:
                    continue
                c = rng.choice(eligible)
                resource = c["resource"]
                free, cause, event = limits[resource]
                unit_ceiling = ceil(
                    c["reference_paise"] * price_factor[c["material_id"]] * 1.07
                )
                freight = 10000 + c["estimated_km"] * 120
                max_packs = min(
                    160, (remaining - freight) // (unit_ceiling * c["pack"])
                )
                if max_packs < 5:
                    continue
                qty = rng.randint(5, max_packs) * c["pack"]
                minutes = c["changeover_min"] + ceil(qty * c["seconds_per_unit"] / 60)
                if minutes > free:
                    continue
                limits[resource][0] -= minutes
                db.execute(
                    "UPDATE resource_month SET used_min=used_min+? WHERE resource=? AND month=?",
                    (minutes, resource, month),
                )
                period, _, ratio = next(
                    (x for x in reversed(risk[sid]) if x[1] <= str(ordered)),
                    (None, None, None),
                )
                if (
                    cause == "NORMAL"
                    and ratio is not None
                    and ratio < 1
                    and rng.random() < 0.27
                ):
                    cause = "LIQUIDITY_PRESSURE"
                if cause == "NORMAL" and rng.random() < 0.095:
                    cause = "TRANSPORT_DELAY"
                number += 1
                remaining -= add_order(
                    db,
                    rng,
                    number,
                    c,
                    ordered,
                    qty,
                    minutes,
                    period,
                    cause,
                    event,
                    price_factor[c["material_id"]],
                )
    db.executescript("""
    CREATE VIEW message_behavior AS
    WITH thread AS (SELECT order_id,min(CASE WHEN kind='REQUEST' THEN sent END) AS requested,
      min(CASE WHEN kind='CONFIRM' THEN sent END) AS confirmed,
      max(kind='ESCALATION') AS escalated FROM messages GROUP BY order_id)
    SELECT supplier_id,count(*) AS conversations,
      round(avg(julianday(confirmed)-julianday(requested)),2) AS avg_response_days,
      sum(escalated) AS escalations FROM thread JOIN orders USING(order_id)
      JOIN eligibility USING(capability) GROUP BY supplier_id;
    CREATE VIEW buyer_relationships AS
    SELECT t.supplier_id,t.since,t.payment_days,t.discount_bp,t.reservation_pct,
     coalesce(p.orders,0) AS historical_orders,p.spend_paise,p.otif_pct,h.overdue_paise,h.avg_days_to_pay,
     b.avg_response_days,b.escalations,m.revisions,m.due AS commitments_due,m.kept AS commitments_met,
     round(100.0*p.spend_paise/f.sales,3) AS three_year_spend_to_sales_pct
    FROM commercial_terms t LEFT JOIN supplier_performance p USING(supplier_id)
    LEFT JOIN payment_history h USING(supplier_id) LEFT JOIN communication_metrics m USING(supplier_id)
    LEFT JOIN message_behavior b USING(supplier_id)
    JOIN (SELECT supplier_id,sum(revenue) AS sales FROM financials WHERE currency='INR' GROUP BY supplier_id) f
    USING(supplier_id);
    """)
    db.commit()
