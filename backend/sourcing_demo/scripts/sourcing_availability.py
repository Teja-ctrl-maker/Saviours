"""Phase 6A-J. Synthetic sourcing assumptions, capacity calendar and dated RFQs."""

from collections import defaultdict
from datetime import date
from math import ceil

if __package__:
    from .disruption_events import shift, draw
else:
    from disruption_events import shift, draw


def calendar(db):
    # A rolling two-month lag prevents future monthly utilization leaking into a quote.
    db.executescript("""
 CREATE TEMP TABLE workdays AS WITH RECURSIVE dates(d) AS
 (VALUES('2024-01-01') UNION ALL SELECT date(d,'+1 day') FROM dates WHERE d<'2027-06-30')
 SELECT d,cast(strftime('%w',d) as integer)+6 AS dow,min('2026-12',strftime('%Y-%m',d,'start of month','-2 months')) prior FROM dates;
 INSERT INTO capacity(resource,day,normal,other,buyer,reserve,maintenance,outage,free)
 WITH projection AS (
  SELECT s.resource,d,s.daily_minutes n,
  coalesce(min(80,(m.other_commitments_min*100)/max(1,m.normal_min)),60) external_pct,
  coalesce(min(15,(m.used_min*100)/max(1,m.normal_min)),5) buyer_pct,s.reserve_pct,
  min(s.daily_minutes,s.maintenance_min_week/s.days_per_week) service,
  coalesce(min(10,m.outage_min*100/max(1,m.normal_min)),0) loss
  FROM schedules s CROSS JOIN workdays LEFT JOIN p2.resource_month m ON m.resource=s.resource and m.month=prior WHERE dow%7<s.days_per_week),
 budget AS (SELECT resource,d,n,service, (n-service)*loss/100 shock,(n-service)*(100-loss)/100 base, external_pct,buyer_pct,reserve_pct FROM projection),
 portions AS (SELECT resource,d,n,service,shock,base*external_pct/100 ext,base*buyer_pct/100 internal,base*min(reserve_pct,100-external_pct-buyer_pct)/100 reserved FROM budget)
 SELECT resource,d,n,ext,internal,reserved,service,shock,n-ext-internal-reserved-service-shock FROM portions ORDER BY resource,d;
 """)


def eligibility(q, r):
    day = r["day"]
    if q["sid"] == r["sid"]:
        return "ORIGINAL"
    if q["onboard"] > day:
        return "NOT_ONBOARDED"
    if (
        not q["approved_from"]
        or not q["approved_until"]
        or not q["approved_from"] <= day <= q["approved_until"]
    ):
        return "SITE_APPROVAL"
    if (
        not q["certificate"]
        or q["status"] != "ISSUED"
        or not q["valid_from"] <= day <= q["valid_to"]
    ):
        return "CERTIFICATE"
    if q["kind"] == "brokerage":
        return "SOURCE_UNVERIFIED"
    return "MATCH"


def capacity_qty(minutes, setup, seconds):
    return max(0, minutes - setup) * 60 // seconds


def required_minutes(q, n):
    return q["setup"] + ceil(n * q["seconds"] / 60) if n else 0


def lot(db, q, day):
    week = shift(day, -date.fromisoformat(day).weekday())
    key = f"{q['site']}/{q['mat']}/{week}"
    row = db.execute("select * from main.lots where lot=?", (key,)).fetchone()
    if not row:
        # One weekly physical pool shared by all plants purchasing this SKU at this site.
        pack = q["pack"]
        finished = pack * draw(key, 75)
        hold = finished * draw(key + "h", 12) // 100
        reserved = finished * draw(key + "r", 65) // 100
        safety = finished // 10
        atp = finished - hold - reserved - safety
        db.execute(
            "insert into main.lots values(?,?,?,?,?,?,?,?,?,?,0)",
            (
                key,
                q["site"],
                q["mat"],
                week,
                shift(week, q["life_days"]),
                finished,
                hold,
                reserved,
                safety,
                atp,
            ),
        )
        return key, atp
    return key, row["atp"] - row["booked"]


class Market:
    def __init__(self, db):
        self.db = db
        self.lookup = defaultdict(list)
        self.cap = {}
        for row in db.execute("select * from qualifications order by cap"):
            self.lookup[row["plant"], row["mat"]].append(row)
            self.cap[row["cap"]] = row
        self.tiers = defaultdict(list)
        for cap, n, bp in db.execute("select * from p2.price_tiers"):
            self.tiers[cap].append((n, bp))
        self.inputs = defaultdict(set)
        for sid, up in db.execute("select direct_id,upstream_id from p2.dependencies"):
            self.inputs[sid].add(up)
        self.sites = {
            site: (zone, parent)
            for site, zone, parent in db.execute(
                "select site,zone_id,parent_company_id from p2.facilities join p2.suppliers using(supplier_id)"
            )
        }
        self.stress = {
            tuple(x)
            for x in db.execute(
                "select scenario,site from p5.facilities join p5.events using(event) where origin='STRESS' and (lost_minutes>0 or kind='FREIGHT_BLOCK')"
            )
        }
        self.kinds = defaultdict(set)
        for po, kind in db.execute("select po,kind from p5.link_review"):
            self.kinds[po].add(kind)
        self.history = defaultdict(list)
        for row in db.execute("""select sid,mat,completed,qty,rejected,contract_due,last_release from p5.purchase_orders
   where last_release is not null and source='PHASE2' order by last_release"""):
            self.history[row["sid"], row["mat"]].append(row)
        self.fin = defaultdict(list)
        for row in db.execute(
            "select supplier_id,period_end,available_on,credit_used,credit_limit from p2.financials order by available_on"
        ):
            self.fin[row[0]].append(row)
        self.permissions = {
            doc: (permission, role, conditions)
            for doc, permission, role, conditions in db.execute(
                "select doc,decision,authority,conditions from p4.permissions where action='BACKUP'"
            )
        }

    def assess(self, r, needs):
        db = self.db
        incident = r["incident"]
        day = r["day"]
        target = r["target"]
        zone, parent = self.sites[r["site"]]
        kinds = self.kinds[r["po"]]
        last = needs[-1][0]
        offers = []
        db.execute(
            "insert into permissions values(?,?,?,?,?,'UNKNOWN','UNKNOWN',0,'REVIEW')",
            (incident, r["doc"], *self.permissions[r["doc"]]),
        )
        db.execute(
            "insert into boundaries values(?,?,?,?)",
            (incident, r["first_need"], last, day),
        )
        db.execute(
            "insert into alternatives values(?,?,?,?,?,?,?,?)",
            (
                incident,
                "WAIT",
                r["sid"],
                r["original_qty"],
                None,
                r["unmitigated"],
                "BASELINE",
                r["scope"],
            ),
        )
        db.execute(
            """insert into alternatives select incident,action,source,qty,days,null,approval,reason from src.mitigation_screen where incident=?""",
            (incident,),
        )
        for action in ["EXPEDITE", "RESCHEDULE"]:
            db.execute(
                "insert into alternatives values(?,?,?,?,?,?,?,?)",
                (
                    incident,
                    action,
                    r["sid"],
                    target,
                    None,
                    None,
                    "REVIEW",
                    "No approved price or revised schedule",
                ),
            )
        for q in self.lookup[r["plant"], r["mat"]]:
            cap = q["cap"]
            seed = f"6106/{incident}/{cap}"
            shared_zone = q["zone"] == zone
            shared_parent = bool(parent and q["parent"] == parent)
            shared_input = len(self.inputs[q["sid"]] & self.inputs[r["sid"]])
            shock = (
                (r["scenario"], q["site"]) in self.stress
                or (
                    shared_zone
                    and bool(kinds & {"FLOOD", "GRID_OUTAGE", "HEAT", "FREIGHT_BLOCK"})
                )
                or bool(shared_input and "INPUT_SHORTAGE" in kinds)
            )
            reason = eligibility(q, r)
            if reason == "MATCH" and shock:
                reason = "COMMON_RISK"
            eligible = reason == "MATCH"
            hist = [
                x for x in self.history[q["sid"], q["mat"]] if x["last_release"] < day
            ]
            n = len(hist)
            otif = (
                sum(x["completed"] <= x["contract_due"] for x in hist) * 10000 // n
                if n
                else None
            )
            rejects = (
                sum(x["rejected"] for x in hist) * 10000 // sum(x["qty"] for x in hist)
                if n
                else None
            )
            late = sum(
                max(
                    0,
                    (
                        date.fromisoformat(x["completed"])
                        - date.fromisoformat(x["contract_due"])
                    ).days,
                )
                for x in hist
            )
            financial = next(
                (x for x in reversed(self.fin[q["sid"]]) if x[2] <= day), None
            )
            pressure = (
                int(financial[3] * 100 >= financial[4] * 85) if financial else None
            )
            issued = shift(day, 1)
            end = shift(last, -q["transit"] - r["inspection"])
            rows = (
                list(
                    db.execute(
                        """select day,normal,free-booked avail from capacity where resource=? and day between ? and ? order by day""",
                        (q["resource"], issued, end),
                    )
                )
                if eligible
                else []
            )
            total = sum(x["normal"] for x in rows)
            free = sum(x["avail"] for x in rows)
            load = 10000 - free * 10000 // total if total else 10000
            key, atp = lot(db, q, day) if eligible else (None, 0)
            ctp = (
                capacity_qty(free, q["setup"], q["seconds"])
                if q["kind"] == "production"
                else 0
            )
            db.execute(
                "insert into candidates values(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    incident,
                    cap,
                    eligible,
                    reason,
                    key,
                    atp,
                    ctp,
                    free,
                    shared_zone,
                    shared_parent,
                    shared_input,
                    shock,
                    n,
                    otif,
                    rejects,
                    late,
                ),
            )
            db.executemany(
                "insert into windows values(?,?,?,?)",
                [(incident, cap, x["day"], x["avail"]) for x in rows],
            )
            db.execute(
                "insert into risk_inputs values(?,?,?,?,?,?,?)",
                (
                    incident,
                    cap,
                    load,
                    financial[1] if financial else None,
                    financial[2] if financial else None,
                    pressure,
                    hist[-1]["last_release"] if n else None,
                ),
            )
            if not eligible:
                continue
            pack = q["pack"]
            minimum = ceil(q["moq"] / pack) * pack
            max_order = max(minimum, ceil(target / pack) * pack)
            # Present a firm tranche by the first deadline with capacity. Later tranches use other sources.
            ready = atp
            qty = 0
            dispatch = issued
            for bound, _ in needs:
                limit = shift(bound, -q["transit"] - r["inspection"])
                if limit < issued:
                    continue
                available = sum(x["avail"] for x in rows if x["day"] <= limit)
                ready = atp + (
                    capacity_qty(available, q["setup"], q["seconds"])
                    if q["kind"] == "production"
                    else 0
                )
                qty = min(max_order, ready // pack * pack)
                if qty >= minimum:
                    break
            minutes = required_minutes(q, max(0, qty - atp))
            left = minutes
            for x in rows:
                if left <= 0:
                    break
                dispatch = x["day"]
                left -= x["avail"]
            arrival = shift(dispatch, q["transit"])
            usable = shift(arrival, r["inspection"])
            state = "OFFERED"
            if issued > end:
                state = "LATE"
            elif qty < minimum or left > 0:
                state = "INSUFFICIENT"
            elif usable > min(q["valid_to"], q["approved_until"]):
                state = "EXPIRING"
            elif draw(seed, 25) == 0:
                state = "DECLINED"
            rfq = db.execute(
                "insert into rfqs values(null,?,?,?,?,?,?,?)",
                (
                    incident,
                    cap,
                    q["sid"] + "/ACCOUNT",
                    target,
                    day,
                    r["first_need"],
                    state,
                ),
            ).lastrowid
            if state != "OFFERED":
                continue
            market = draw(q["family"] + day[:7], 601) - 300
            volume = max(
                [bp for minimum_qty, bp in self.tiers[cap] if minimum_qty <= minimum]
                or [0]
            )
            urgency = q["expedited_pct"] * 100
            load_bp = max(0, load - 7000) // 3
            negotiated = draw(seed + "nego", 151)
            weight = q["grams"] * qty
            freight = 50000 + q["km"] * (90 + ceil(weight / 100000))
            db.execute(
                "insert into prices values(?,?,?,?,?,?,?,?,?,?)",
                (
                    rfq,
                    q["reference_price"],
                    load_bp,
                    market,
                    volume,
                    q["discount_bp"],
                    urgency,
                    negotiated,
                    weight,
                    q["km"],
                ),
            )
            for rev in (1, 2):
                discount = volume + q["discount_bp"] + (negotiated if rev == 2 else 0)
                price = (
                    q["reference_price"]
                    * (10000 + market + load_bp + urgency - discount)
                    + 5000
                ) // 10000
                expires = min(dispatch, shift(issued, 2))
                db.execute(
                    "insert into quotes values(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        rfq,
                        rev,
                        issued,
                        expires,
                        qty,
                        price,
                        freight,
                        market,
                        urgency,
                        discount,
                        q["payment_days"],
                        min(100, q["advance_pct"] + 10 * int(bool(pressure))),
                        dispatch,
                        arrival,
                        usable,
                        ready,
                        q["mode"],
                    ),
                )
            reliability = (
                sum(x["completed"] <= x["contract_due"] for x in hist) + 8
            ) / (n + 10)
            offers.append(
                dict(
                    rfq=rfq,
                    cap=cap,
                    qty=qty,
                    usable=usable,
                    dispatch=dispatch,
                    lot=key,
                    atp=atp,
                    pack=pack,
                    moq=q["moq"],
                    price=price,
                    freight=freight,
                    expires=expires,
                    zone=q["zone"],
                    parent=q["parent"],
                    reliability=reliability,
                    reject_bp=rejects if rejects is not None else 200,
                )
            )
        return offers
