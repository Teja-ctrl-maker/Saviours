"""Network-aware event replay and isolated weekly stress tests. Dates are inclusive unless noted."""

from collections import defaultdict
from datetime import date, timedelta
from hashlib import sha256
from math import ceil

SEED = 5105
END = "2027-06-30"
REPLAY = "REPLAY"


def shift(d, n):
    return (date.fromisoformat(d) + timedelta(days=n)).isoformat()


def gap(a, b):
    return (date.fromisoformat(a) - date.fromisoformat(b)).days


def draw(key, n):
    return int(sha256(f"{SEED}/{key}".encode()).hexdigest()[:12], 16) % n


def buffer_loss(days, buffer, share):
    return max(0, days - buffer), share


def severity(pct, days):
    if pct is None:
        return "UNKNOWN"
    score = pct * days
    return (
        "CRITICAL"
        if score >= 700
        else "HIGH"
        if score >= 300
        else "MEDIUM"
        if score >= 100
        else "LOW"
    )


def effective_due(original, change, when):
    if (
        change
        and change["status"] == "APPROVED"
        and change["kind"] == "EXTENSION"
        and max(change["known"], change["effective"]) <= when
    ):
        return change["new_due"]
    return original


class Network:
    def __init__(self, db):
        self.db = db
        self.sites = {}
        self.by_supplier = defaultdict(list)
        self.by_node = defaultdict(list)
        self.by_zone = defaultdict(list)
        self.inputs = defaultdict(list)
        self.buyers = defaultdict(list)
        self.hazards = {}
        self.transfers = defaultdict(list)
        self.routes = defaultdict(list)
        self.by_site = defaultdict(list)
        for row in db.execute("""select site,supplier_id,zone_id,city_id,region_id,country_code,latitude,longitude,timezone,resource,
  daily_minutes,days_per_week,backup_kw,fuel_l,consumption_lph,target_hours,modeled_recovery_hours,opened_year
  from p2.resources join p2.facilities using(site) join p2.industrial_zones using(zone_id) join p2.cities using(city_id)
  join p2.regions using(region_id) join p2.schedules using(site) join p2.utilities using(site) join p2.continuity using(site) order by site"""):
            site = row["site"]
            self.sites[site] = row
            self.by_supplier[row["supplier_id"]].append(site)
            self.by_zone[row["zone_id"]].append(site)
        for site, node in db.execute(
            "select site,node from p2.connections order by site"
        ):
            if site in self.sites:
                self.by_node[node].append(site)
        for x in db.execute(
            "select * from p2.dependencies order by direct_id,upstream_id"
        ):
            self.inputs[x["direct_id"]].append(x)
            self.buyers[x["upstream_id"]].append(x)
        for site, hazard, level, pct in db.execute(
            """select site,hazard,simulated_level,modeled_loss_pct from p2.exposure join p2.facilities using(site) join p2.hazard_profiles using(zone_id,hazard)"""
        ):
            self.hazards[site, hazard] = (level, pct)
        for site, valid, expires, dest in db.execute(
            """select r.site,approval_date,expires,destination from p2.transfer_qualifications join p2.capabilities using(capability) join p2.resources r using(resource) where compatible=1 and approval_date is not null"""
        ):
            self.transfers[site].append((valid, expires, dest))
        for x in db.execute("select * from p2.routes order by site,plant_id"):
            self.routes[x["site"]].append(x)

    def event(self, key, case, kind, source, start, days, pct, legacy=None):
        category, scope = {
            "GRID_OUTAGE": ("UTILITY", "NETWORK"),
            "INPUT_SHORTAGE": ("MATERIAL", "UPSTREAM"),
            "FLOOD": ("WEATHER", "ZONE"),
            "HEAT": ("WEATHER", "ZONE"),
            "MACHINE_FAILURE": ("EQUIPMENT", "SITE"),
            "FREIGHT_BLOCK": ("LOGISTICS", "NETWORK"),
            "LABOR_SHORTAGE": ("WORKFORCE", "SITE"),
        }[kind]
        history = case == REPLAY
        detected = None if history else start
        # Forward schedules allow eight days before route transit. Announced closures begin at planned dispatch.
        if kind == "FREIGHT_BLOCK":
            start = shift(start, 8)
        self.db.execute(
            "insert into events values(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                key,
                case,
                "P2_EVENT" if history else "STRESS",
                legacy,
                category,
                kind,
                scope,
                source,
                start,
                detected,
                None if history else shift(start, days),
                shift(start, days) if history else None,
                days,
                pct,
                severity(pct, days),
                "ENDED" if history else "PROJECTED",
            ),
        )
        if kind == "INPUT_SHORTAGE":
            for dep in self.buyers[source]:
                direct = dep["direct_id"]
                active, loss = buffer_loss(days, dep["buffer_days"], dep["share_pct"])
                self.db.execute(
                    "insert into propagation values(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        key,
                        source,
                        direct,
                        dep["input_category"],
                        dep["share_pct"],
                        dep["buffer_days"],
                        dep["switching_days"],
                        dep["switch_cost_paise"],
                        shift(start, dep["buffer_days"]) if active else None,
                        active,
                        loss if active else 0,
                        1,
                        source,
                    ),
                )
                for site in self.by_supplier[direct]:
                    self.location(
                        key,
                        case,
                        site,
                        kind,
                        start,
                        active,
                        loss if active else 0,
                        scope,
                        None,
                        dep["buffer_days"],
                    )
        else:
            sites = (
                self.by_node[source]
                if scope == "NETWORK"
                else self.by_zone[source]
                if scope == "ZONE"
                else [source]
            )
            for site in sites:
                self.location(
                    key,
                    case,
                    site,
                    kind,
                    start,
                    days,
                    pct,
                    scope,
                    source if scope == "NETWORK" else None,
                    0,
                )

    def location(
        self, key, case, site, kind, start, days, pct, scope, node, offset, plant=None
    ):
        f = self.sites[site]
        if f["opened_year"] > int(start[:4]):
            return
        hazard = {"GRID_OUTAGE": "outage", "FLOOD": "flood", "HEAT": "heat"}.get(kind)
        level = None
        if hazard:
            level, pct = self.hazards[site, hazard]
        freight = kind == "FREIGHT_BLOCK"
        if freight:
            pct = 0
        self.db.execute(
            "insert into locations values(?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                key,
                site,
                f["supplier_id"],
                f["zone_id"],
                f["city_id"],
                f["region_id"],
                f["country_code"],
                f["latitude"],
                f["longitude"],
                f["timezone"],
                node,
                level,
                scope,
            ),
        )
        if scope != "ORDER":
            daily = f["daily_minutes"]
            hrs = (
                round(f["fuel_l"] / f["consumption_lph"], 2)
                if f["consumption_lph"] and f["backup_kw"]
                else None
            )
            candidates = len(
                {
                    dest
                    for a, b, dest in self.transfers[site]
                    if a <= start and b and b >= start
                }
            )
            lost = daily * days * pct // 100
            self.db.execute(
                "insert into facilities values(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    key,
                    site,
                    f["resource"],
                    daily,
                    pct,
                    days,
                    lost,
                    f["backup_kw"],
                    hrs,
                    f["target_hours"],
                    f["modeled_recovery_hours"],
                    candidates,
                    "P2_MONTHLY_POTENTIAL" if case == REPLAY else "STRESS_POTENTIAL",
                ),
            )
            if case != REPLAY and (days and pct or freight):
                self.by_site[case, site].append(
                    (key, offset, days, pct, days if freight else 0)
                )
        for route in self.routes[site]:
            if plant and route["plant_id"] != plant:
                continue
            self.db.execute(
                "insert into routes values(?,?,?,?,?,?,?,?)",
                (
                    key,
                    site,
                    route["plant_id"],
                    route["estimated_km"],
                    route["mode"],
                    route["transit_days"],
                    days if freight else None if scope == "ORDER" else 0,
                    "RESTRICTED"
                    if freight
                    else "UNKNOWN"
                    if scope == "ORDER"
                    else "NO_ROUTE_SHOCK",
                ),
            )

    def replay(self):
        db = self.db
        db.execute(
            "insert into cases values('REPLAY','HISTORY',null,null,'Phase 2 facts with Phase 3 and Phase 4 outcomes')"
        )
        for eid, source, kind, start, days, pct in db.execute(
            "select * from p2.disruptions order by event_id"
        ):
            self.event(f"E{eid}", REPLAY, kind, source, start, days, pct, eid)
        db.execute("""insert into monthly_capacity select m.resource,m.month,r.site,'E'||event_id,normal_min,outage_min,maintenance_min,other_commitments_min,reserve_min,free_min,used_min
  from p2.resource_month m join p2.resources r using(resource) where event_id is not null""")
        for po, site, plant, cause, reported in db.execute(
            """select po,site,plant,cause,recorded from purchase_orders join p2.orders on po=order_id join promises using(po) where revision=1 and cause in ('TRANSPORT_DELAY','LIQUIDITY_PRESSURE') order by po"""
        ):
            key = "REPORT-" + po
            db.execute(
                "insert into events values(?,?,?,null,? ,?,'ORDER',?,null,?,null,null,null,null,'UNKNOWN','REPORTED')",
                (
                    key,
                    REPLAY,
                    "P2_REPORT",
                    "LOGISTICS" if cause == "TRANSPORT_DELAY" else "FINANCIAL",
                    cause,
                    po,
                    reported,
                ),
            )
            self.location(
                key, REPLAY, site, cause, reported, None, None, "ORDER", None, 0, plant
            )

    def stress(self):
        db = self.db
        kinds = [
            "GRID_OUTAGE",
            "INPUT_SHORTAGE",
            "FLOOD",
            "HEAT",
            "FREIGHT_BLOCK",
            "LABOR_SHORTAGE",
            "MACHINE_FAILURE",
        ]
        for (start,) in db.execute(
            "select distinct ordered from purchase_orders where source='FORWARD' order by ordered"
        ):
            case = "WEEK-" + start
            db.execute(
                "insert into cases values(?,?,?,?,?)",
                (
                    case,
                    "ISOLATED_STRESS",
                    start,
                    7,
                    "One independent order cohort. Baseline is the original schedule.",
                ),
            )
            orders = list(
                db.execute(
                    "select * from purchase_orders where source='FORWARD' and ordered=? order by po",
                    (start,),
                )
            )
            seeds = set()
            for o in orders:
                po, site, sid = o["po"], o["site"], o["sid"]
                if draw(po + "/test", 100) >= 35:
                    continue
                kind = kinds[draw(po + "/kind", len(kinds))]
                zone = self.sites[site]["zone_id"]
                if kind == "INPUT_SHORTAGE":
                    deps = self.inputs[sid]
                    if not deps:
                        continue
                    source = deps[draw(po, len(deps))]["upstream_id"]
                elif kind in ("GRID_OUTAGE", "FREIGHT_BLOCK"):
                    source = ("grid" if kind == "GRID_OUTAGE" else "freight") + zone
                elif kind in ("HEAT", "FLOOD"):
                    source = zone
                else:
                    source = site
                seeds.add((kind, source))
            for kind, source in sorted(seeds):
                key = f"S-{start}-{kind}-{source}"
                days = 2 + draw(key, 6)
                pct = (
                    30 + draw(key + "/loss", 61)
                    if kind in ("LABOR_SHORTAGE", "MACHINE_FAILURE")
                    else 100
                )
                self.event(key, case, kind, source, start, days, pct)
            delays = {}
            for (scenario, site), events in sorted(self.by_site.items()):
                if scenario != case:
                    continue
                f = self.sites[site]
                daily = f["daily_minutes"]
                lost = 0
                for i in range(7):
                    d = shift(start, i)
                    normal = (
                        daily
                        if date.fromisoformat(d).weekday() < f["days_per_week"]
                        else 0
                    )
                    pct, event = max(
                        (
                            (loss, e)
                            for e, offset, n, loss, extra in events
                            if loss and offset <= i < offset + n
                        ),
                        default=(0, None),
                    )
                    minutes = normal * pct // 100
                    db.execute(
                        "insert into stress_capacity values(?,?,?,?,?,?,?)",
                        (
                            case,
                            f["resource"],
                            d,
                            event,
                            normal,
                            minutes,
                            normal - minutes,
                        ),
                    )
                    lost += minutes
                delays[site] = ceil(lost / daily) + max(x[4] for x in events)
            for o in orders:
                site = o["site"]
                delay = delays.get(site, 0)
                for key, offset, n, pct, extra in self.by_site[case, site]:
                    db.execute(
                        "insert into links values(?,?,?,?,?,?,?,?)",
                        (
                            key,
                            o["po"],
                            site,
                            o["plant"],
                            "STRESS_EXPOSURE",
                            None,
                            n,
                            o["qty"],
                        ),
                    )
                eta = shift(o["due"], delay)
                affected = o["qty"] if delay else 0
                db.execute(
                    "insert into impacts values(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        case,
                        o["po"],
                        start,
                        o["due"],
                        None,
                        None,
                        o["due"],
                        eta,
                        shift(eta, 1),
                        delay,
                        affected,
                        o["qty"] - affected,
                        affected * o["paise"],
                        "STRESS" if delay else "CONTROL",
                    ),
                )


def replay_orders(db):
    db.execute("""insert into links
 select coalesce('E'||h.event_id,'REPORT-'||po),po,site,plant,
 case when h.event_id is null then 'REPORTED_ONLY' when date(started,'+'||duration_days||' days')<=ordered or coalesce(g.impact_start,started)>p.due then 'MONTHLY_ONLY' else 'MONTHLY_LINK' end,
 recorded,case when h.event_id is not null then max(0,cast(julianday(min(date(started,'+'||duration_days||' days'),date(p.due,'+1 day')))-julianday(max(coalesce(g.impact_start,started),ordered)) as integer)) end,p.qty
 from purchase_orders p join p2.orders h on po=h.order_id left join p2.disruptions d using(event_id) left join propagation g on g.event='E'||h.event_id and g.direct=p.sid join promises using(po)
 where revision=1 and cause!='NORMAL'""")
    db.execute("""insert into impacts select 'REPLAY',p.po,coalesce(c1.recorded,c0.recorded,ordered),
 case when status='APPROVED' and kind='EXTENSION' and max(known,effective)<=coalesce(c1.recorded,c0.recorded,ordered) then new_due else due end,
 case when c1.recorded is not null then c0.promised end,coalesce(c1.promised,c0.promised),due,coalesce(c1.promised,c0.promised),
 date(coalesce(c1.promised,c0.promised),'+1 day'),
 max(0,cast(julianday(coalesce(c1.promised,c0.promised))-julianday(case when status='APPROVED' and kind='EXTENSION' and max(known,effective)<=coalesce(c1.recorded,c0.recorded,ordered) then new_due else due end) as integer)),
 coalesce(c1.quantity,0),qty-coalesce(c1.quantity,0),coalesce(c1.quantity,0)*paise,
 case when c1.promised is not null then 'REVISION' when c0.promised is not null then 'CONFIRMATION' else 'NO_PROMISE' end
 from purchase_orders p join promises c0 on p.po=c0.po and c0.revision=0 left join promises c1 on p.po=c1.po and c1.revision=1 left join changes on p.po=changes.po
 where p.source='PHASE2' """)
