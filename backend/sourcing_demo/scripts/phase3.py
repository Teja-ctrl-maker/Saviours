"""Offline Phase 3 inventory simulation. All quantities are integer base units and money is paise."""

from collections import defaultdict, Counter, deque
from datetime import date, timedelta
from math import ceil
from pathlib import Path

if __package__:
    from .supplier_pilot import read_rows
else:
    from supplier_pilot import read_rows
from random import Random
from statistics import mean, pstdev, NormalDist
import hashlib
import sqlite3
import tempfile

if __package__:
    from .facilities import distance
else:
    from facilities import distance

ROOT = Path(__file__).resolve().parents[3]
SOURCE = ROOT / "outputs/phase2/synthetic_phase2.sqlite"
OUT = ROOT / "outputs/phase3"
START = date(2024, 1, 1)
CUT = date(2027, 1, 1)
END = date(2027, 6, 30)
DAY = timedelta(days=1)
SEED = 4207
SPECIAL = [
    "Transmission",
    "Electric drive",
    "Hydraulic control",
    "Electrical assembly",
    "Industrial gearbox",
]
# grams per unit, pack, pallet size, shelf life in days
SPEC = {
    "Industrial bearing": (250, 20, 1000, 1825),
    "Electric motor": (12000, 1, 40, 1825),
    "Industrial valve": (2300, 5, 200, 1460),
    "Gear assembly": (6500, 1, 80, 1825),
    "Industrial fastener": (25, 100, 10000, 1825),
    "Industrial sensor": (100, 10, 1000, 730),
    "Steel sheet": (1000, 10, 1000, 1095),
    "Electrical cable": (170, 50, 2000, 1095),
}


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(2**20), b""):
            h.update(chunk)
    return h.hexdigest()


def gross(q):
    return q + q // 100


def policy(demand, leads, service, price):
    mu = mean(demand)
    sd = pstdev(demand)
    lt = mean(leads) if leads else 14
    ls = pstdev(leads) if leads else 0
    z = NormalDist().inv_cdf(service)
    fixed = ceil(mu * 7)
    regular = ceil(z * sd * lt**0.5)
    combined = ceil(z * (lt * sd**2 + mu**2 * ls**2) ** 0.5)
    width = max(1, ceil(lt))
    windows = sorted(sum(demand[i : i + width]) for i in range(len(demand) - width + 1))
    empirical = (
        max(0, ceil(windows[ceil(service * len(windows)) - 1] - mu * lt))
        if windows
        else None
    )
    weeks = [sum(demand[i - 7 : i]) for i in range(len(demand), 6, -7)]
    cv = pstdev(weeks) / mean(weeks) if len(weeks) >= 4 and sum(weeks) else float("inf")
    xyz = "NONE" if not mu else "X" if cv <= 0.25 else "Y" if cv <= 0.75 else "Z"
    if len(leads) < 5 or len(demand) < 30 or mu == 0:
        method, safety = "FALLBACK", fixed
    elif xyz == "Z" and empirical is not None:
        method, safety = "EMPIRICAL", empirical
    elif not ls:
        method, safety = "DEMAND", regular
    else:
        method, safety = "COMBINED", combined
    return (
        xyz,
        mu,
        sd,
        lt,
        ls,
        len(leads),
        method,
        fixed,
        regular,
        combined,
        empirical,
        safety,
        ceil(mu * lt + safety),
        ceil((2 * 365 * mu * 200000 / (price * 0.2)) ** 0.5),
    )


def projection(balance, safety, flows):
    breach = stockout = recovery = None
    peak = 0
    for day, delta in flows:
        balance += delta
        if balance < safety and not breach:
            breach = day
        if balance < 0:
            stockout = stockout or day
            peak = max(peak, -balance)
        elif stockout and not recovery:
            recovery = day
    return breach, stockout, peak, recovery


class Model:
    def __init__(self, db, src):
        self.db = db
        self.src = src
        self.rng = Random(SEED)
        self.events = defaultdict(list)
        self.promises = defaultdict(list)
        self.po_events = defaultdict(list)
        self.remaining = Counter()
        self.stock = Counter()
        self.hold = Counter()
        self.avg = Counter()
        self.lots = defaultdict(list)
        self.leads = defaultdict(list)
        self.demand = defaultdict(Counter)
        self.history = defaultdict(lambda: deque(maxlen=365))
        self.plan = {}
        self.jobs = defaultdict(list)
        self.queue = []
        self.caps = defaultdict(list)
        self.bom = {}
        self.sub = {}
        self.coords = {}
        self.minutes = Counter()
        self.next_po = self.next_transfer = 0
        self.sql = db.execute
        self.tables = {}
        self.db.executescript((ROOT / "database/schema/phase3.sql").read_text())
        self.add(
            "metadata",
            "SYNTHETIC",
            "2024-01 to 2026-12 reconstructed",
            "2027-01 to 2027-06 simulated",
            digest(SOURCE),
            SEED,
        )

    def add(self, table, *args):
        if table not in self.tables:
            self.tables[table] = (
                f"INSERT INTO {table} VALUES(" + ",".join("?" for _ in args) + ")"
            )
        return self.sql(
            self.tables[table],
            tuple(str(x) if isinstance(x, date) else x for x in args),
        ).lastrowid

    def setup(self):
        for i, (p, city, lat, lon, tz) in enumerate(
            self.src.execute(
                "select plant_id,city,latitude,longitude,timezone from buyer_plants join cities using(city_id) order by 1"
            )
        ):
            self.coords[p] = (lat, lon)
            self.add("plants", p, city, SPECIAL[i], lat, lon, tz)
            for kind in ["HOLD", "RAW", "WIP", "FG", "REJECT", "RESERVE"]:
                wh = p + "-" + kind
                self.add(
                    "warehouses",
                    wh,
                    p,
                    kind,
                    18000 if kind == "RAW" else 4000,
                    15000000,
                    800,
                )
                for j in range(8):
                    self.add("locations", wh + str(j), wh, j)
            for j in range(8):
                self.add("lines", p + "-L" + str(j), p, 2, 480, 30, 30, 870, 600000)
        self.price = {}
        self.family = {}
        self.life = {}
        self.units = {}
        for m, name, unit, cost in self.src.execute(
            "select material_id,name,unit,reference_paise from materials order by 1"
        ):
            family = name.rsplit(" ", 1)[0]
            self.price[m] = cost
            self.family[m] = family
            self.units[m] = unit
            self.life[m] = SPEC[family][-1]
            self.add("materials", m, name, family, unit, cost, *SPEC[family], 1, "DRY")
        self.volumes = {
            (p, m): n
            for p, m, n in self.src.execute("""select plant_id,material_id,sum(s.qty-s.rejected)
   from shipments s join orders using(order_id) join eligibility using(capability) group by 1,2 order by 1,2""")
        }
        for (p, m), n in self.volumes.items():
            vital = self.family[m] in [
                "Electric motor",
                "Industrial bearing",
                "Gear assembly",
                "Industrial sensor",
            ]
            self.add(
                "policies",
                p,
                m,
                p + "-RAW" + str(list(SPEC).index(self.family[m])),
                n,
                "V" if vital else "E",
                0.99 if vital else 0.95,
                7,
            )
        for (
            cap,
            sid,
            site,
            p,
            m,
            approved,
            expires,
            moq,
            pack,
            lead,
            kind,
            res,
            seconds,
            setup,
            capacity,
        ) in self.src.execute("""select e.capability,e.supplier_id,e.site,e.plant_id,e.material_id,
  max(e.approved_from,e.valid_from),min(e.approved_until,e.valid_to),minimum_qty,pack,transit_days+8,e.kind,e.resource,seconds_per_unit,changeover_min,daily_minutes
  from eligibility e join capabilities c using(capability) join routes r on r.site=e.site and r.plant_id=e.plant_id join resources x on x.resource=e.resource
  where snapshot_status='ELIGIBLE' order by 1"""):
            k = (p, m)
            if k not in self.volumes:
                continue
            price = round(self.price[m] * self.rng.uniform(0.94, 1.11))
            self.add(
                "suppliers",
                cap,
                sid,
                site,
                p,
                m,
                approved,
                expires,
                moq,
                pack,
                lead,
                price,
                120000,
                kind,
                res,
                seconds,
                setup,
            )
            self.caps[k].append(
                (
                    price,
                    lead,
                    cap,
                    sid,
                    site,
                    expires,
                    moq,
                    pack,
                    res,
                    seconds,
                    setup,
                    capacity,
                )
            )
        for (
            po,
            p,
            m,
            sid,
            site,
            ordered,
            due,
            qty,
            price,
        ) in self.src.execute("""select order_id,plant_id,material_id,supplier_id,site,ordered_on,due,qty,unit_paise
    from orders join eligibility using(capability) join quotes using(order_id) order by 1"""):
            self.add(
                "purchases", po, p, m, sid, site, ordered, due, qty, price, "PHASE2"
            )
            self.po_events[date.fromisoformat(ordered)].append(
                ((p, m), po, date.fromisoformat(due) + DAY, qty)
            )
        for (
            po,
            batch,
            p,
            m,
            arr,
            n,
            bad,
            price,
            ordered,
        ) in self.src.execute("""select order_id,batch,plant_id,material_id,arrival,s.qty,s.rejected,unit_paise,ordered_on
   from shipments s join orders using(order_id) join eligibility using(capability) join quotes using(order_id) order by arrival,order_id,batch"""):
            self.receipt(
                (p, m),
                po,
                batch,
                date.fromisoformat(arr),
                n,
                bad,
                price,
                date.fromisoformat(ordered),
            )
        self.db.executescript("""CREATE VIEW outstanding_phase2 AS SELECT po,p.qty-coalesce(sum(l.qty),0) AS pending
    FROM purchases p LEFT JOIN lots l USING(po) WHERE p.source='PHASE2' GROUP BY po HAVING pending>0;
    INSERT INTO exceptions SELECT 'UNCONFIRMED BALANCE',po,pending,'Excluded from usable receipts pending confirmation' FROM outstanding_phase2;""")
        self.products()

    def products(self):
        rng = self.rng
        self.priority = {}
        for i in range(120):
            cid = f"C-{i:03}"
            rank = rng.choice([1, 2, 2, 3])
            self.priority[cid] = rank
            self.add(
                "customers",
                cid,
                ["OEM", "Distributor", "Aftermarket"][rank - 1],
                rank,
                1,
                30 + rank * 10,
            )
        for idx, p in enumerate(self.coords):
            groups = defaultdict(list)
            for (plant, m), n in self.volumes.items():
                if p == plant:
                    groups[self.family[m]].append(m)
            for group in groups.values():
                group.sort(key=lambda m: self.volumes[p, m])
            size = max(map(len, groups.values()))
            variants = [[] for _ in range(size)]
            for group in groups.values():
                for j, m in enumerate(group):
                    variants[round(j * (size - 1) / (len(group) - 1))].append(m)
            # Fill sparse variants with shared high-volume components. Keep family substitutions explicit.
            for j, parts in enumerate(variants):
                for family, group in groups.items():
                    if len(parts) >= 6:
                        break
                    if not any(self.family[m] == family for m in parts):
                        parts.append(group[-1])
            usage = Counter(m for parts in variants for m in parts)
            for j, parts in enumerate(variants):
                sku = f"FG-{idx + 1}-{j + 1:02}"
                net = min(self.volumes[p, m] / usage[m] for m in parts)
                target = max(2, min(180, int(net * 0.91 / 156)))
                bom = {
                    m: max(
                        1,
                        min(
                            10,
                            round(
                                self.volumes[p, m] * 0.88 / (usage[m] * target * 156)
                            ),
                        ),
                    )
                    for m in parts
                }
                self.bom[sku] = bom
                cost = sum(self.price[m] * q for m, q in bom.items()) + 200000
                line = p + "-L" + str(j % 8)
                self.add(
                    "products",
                    sku,
                    p,
                    SPECIAL[idx],
                    j + 1,
                    round(cost * 1.4),
                    cost,
                    target,
                )
                for step, name in enumerate(
                    ["Preparation", "Assembly", "Inspection"], 1
                ):
                    self.add("routing", sku, step, name, line, 5, [1, 2, 1][step - 1])
                for rev, start, end in [
                    (1, "2024-01-01", "2025-12-31"),
                    (2, "2026-01-01", "2027-06-30"),
                ]:
                    for half in range(2):
                        sub = sku + "-A" + str(half)
                        self.add("bom", sku, rev, sub, 1, "pcs", 0, start, end)
                        for m in parts[half::2]:
                            self.add(
                                "bom",
                                sub,
                                rev,
                                m,
                                bom[m],
                                self.units[m],
                                100,
                                start,
                                end,
                            )
                for m in parts:
                    group = groups[self.family[m]]
                    alt = group[(group.index(m) + 1) % len(group)]
                    ok = rng.random() < 0.25
                    self.add(
                        "substitutions",
                        p,
                        sku,
                        m,
                        alt,
                        1,
                        "SIMULATED APPROVAL" if ok else "REVIEW",
                        1,
                    )
                    if ok:
                        self.sub[sku, m] = alt
                day = START + DAY * ((j // 8 + idx) % 5)
                # Repeat OEM products, seasonal campaigns and less frequent service kits.
                demand_rng = Random(f"{SEED}-profile-{sku}")
                profile = (
                    "SERVICE"
                    if target <= 85 and j % 3 == 0
                    else "SEASONAL"
                    if j % 3 == 1
                    else "REPEAT"
                )
                self.add("demand_profiles", sku, profile)
                while day <= END:
                    forecast = max(
                        1, round(target * (1.12 if day.month in (9, 10, 11) else 0.95))
                    )
                    if profile == "SEASONAL":
                        forecast = max(
                            1,
                            round(
                                target * (1.55 if day.month in (3, 6, 9, 12) else 0.725)
                            ),
                        )
                    if profile == "SERVICE":
                        # Unconfirmed weeks keep a forecast but release no manufacturing order.
                        if demand_rng.random() < 0.46:
                            self.add(
                                "forecast",
                                sku,
                                day - 21 * DAY,
                                day,
                                forecast,
                                0,
                                forecast,
                            )
                            day += 7 * DAY
                            continue
                        multiplier = rng.uniform(1.45, 2.15)
                    else:
                        multiplier = rng.uniform(0.72, 1.25)
                    qty = min(200, max(1, round(forecast * multiplier)))
                    cust = rng.choice(list(self.priority))
                    so = "SO-" + sku + str(day)
                    job = "MO-" + sku + str(day)
                    self.add(
                        "forecast",
                        sku,
                        day - 21 * DAY,
                        day,
                        forecast,
                        qty,
                        max(0, forecast - qty),
                    )
                    self.add(
                        "sales",
                        so,
                        cust,
                        sku,
                        day - 14 * DAY,
                        day + 3 * DAY,
                        qty,
                        round(cost * 1.4),
                    )
                    self.add(
                        "jobs", job, so, line, day, qty, 1 if day.year < 2026 else 2
                    )
                    self.jobs[day].append(
                        [
                            day,
                            self.priority[cust],
                            job,
                            sku,
                            p,
                            line,
                            qty,
                            round(cost * 1.4) - cost,
                            0,
                        ]
                    )
                    for m, q in bom.items():
                        self.add("requirements", job, m, day, q * qty, gross(q * qty))
                        self.demand[p, m][day] += gross(q * qty)
                    day += 7 * DAY

    def receipt(self, k, po, batch, arrival, n, bad, price, ordered):
        lot = po + "/" + str(batch)
        release = arrival + DAY
        expiry = arrival + DAY * self.life[k[1]]
        self.add("lots", lot, po, batch, arrival, release, expiry, n, bad)
        self.events[arrival].append((k, lot, n, bad, price, expiry, ordered))

    def move(self, day, k, lot, source, dest, kind, n, price, ref):
        if n:
            self.add("ledger", None, day, lot, k[1], source, dest, kind, n, price, ref)

    def put(self, day, k, lot, n, price, expiry, src, ref):
        if not n:
            return
        self.avg[k] = (
            self.stock[k] * self.avg[k] + n * price + (self.stock[k] + n) // 2
        ) // (self.stock[k] + n)
        self.stock[k] += n
        self.lots[k].append([expiry, lot, n])
        self.lots[k].sort()
        self.move(day, k, lot, src, k[0] + "-RAW", "RELEASE", n, price, ref)

    def take(self, day, k, n, ref, transfer=None):
        if n > self.stock[k]:
            raise ValueError("Overdraw")
        self.stock[k] -= n
        while n:
            expiry, lot, left = self.lots[k][0]
            q = min(left, n)
            raw = k[0] + "-RAW"
            if transfer:
                target, eta = transfer
                self.move(day, k, lot, raw, "TRANSIT", "TRANSFER", q, self.avg[k], ref)
                self.transit[eta].append((target, lot, q, self.avg[k], expiry, ref))
            else:
                self.move(day, k, lot, raw, k[0] + "-WIP", "ISSUE", q, self.avg[k], ref)
                self.move(
                    day,
                    k,
                    lot,
                    k[0] + "-WIP",
                    "CONSUMED",
                    "CONSUME",
                    q,
                    self.avg[k],
                    ref,
                )
            n -= q
            if left == q:
                self.lots[k].pop(0)
            else:
                self.lots[k][0][2] -= q

    def receive(self, day):
        for k, lot, n, bad, price, expiry, ordered in self.events.pop(day - DAY, []):
            self.hold[k] -= n
            self.remaining[lot.split("/")[0]] -= n
            src = k[0] + "-HOLD"
            self.move(day, k, lot, src, k[0] + "-REJECT", "REJECT", bad, price, lot)
            self.move(
                day, k, lot, k[0] + "-REJECT", "SUPPLIER", "RETURN", bad, price, lot
            )
            self.put(day, k, lot, n - bad, price, expiry, src, lot)
            if n > bad:
                self.leads[k].append((day - ordered).days)
        for k, lot, n, bad, price, expiry, ordered in self.events[day]:
            self.hold[k] += n
            self.move(day, k, lot, "SUPPLIER", k[0] + "-HOLD", "RECEIVE", n, price, lot)
        for k, lot, n, price, expiry, ref in self.transit.pop(day, []):
            self.put(day, k, lot, n, price, expiry, "TRANSIT", ref)
        for k, lots in self.lots.items():
            while lots and lots[0][0] <= day:
                _, lot, n = lots.pop(0)
                self.stock[k] -= n
                self.move(
                    day, k, lot, k[0] + "-RAW", "SCRAP", "EXPIRE", n, self.avg[k], lot
                )

    def review(self, day):
        totals = {k: sum(self.history[k]) * self.price[k[1]] for k in self.volumes}
        byplant = Counter()
        for k, total in totals.items():
            byplant[k[0]] += total
        spent = Counter()
        for k in sorted(totals, key=totals.get, reverse=True):
            p, m = k
            share = spent[p] / max(1, byplant[p])
            abc = (
                "NONE"
                if not totals[k]
                else "A"
                if share < 0.8
                else "B"
                if share < 0.95
                else "C"
            )
            spent[p] += totals[k]
            service = (
                0.99
                if self.family[m]
                in [
                    "Electric motor",
                    "Industrial bearing",
                    "Gear assembly",
                    "Industrial sensor",
                ]
                else 0.95
            )
            values = policy(
                list(self.history[k])[-90:] or [0],
                self.leads[k][-35:],
                service,
                self.price[m],
            )
            self.add("planning", day, p, m, abc, *values)
            self.plan[k] = values[-3:]

    def replenish(self, day, k, position, backlog):
        p, m = k
        safety, rop, eoq = self.plan[k]
        if position > rop:
            return
        need = max(
            1,
            rop
            - position
            + ceil(sum(self.history[k]) / max(1, len(self.history[k])) * 7),
        )
        choices = []
        for (
            price,
            lead,
            cap,
            sid,
            site,
            expires,
            minimum,
            pack,
            res,
            seconds,
            setup,
            capacity,
        ) in self.caps[k]:
            if expires < str(day):
                continue
            qty = ceil(max(need, min(eoq, max(need, 2 * rop)), minimum) / pack) * pack
            minutes = setup + ceil(qty * seconds / 60)
            if self.minutes[res, day] + minutes <= capacity * 7 // 2:
                choices.append(
                    (
                        qty * price + 120000,
                        lead,
                        cap,
                        sid,
                        site,
                        qty,
                        price,
                        res,
                        minutes,
                        capacity,
                    )
                )
        if not choices:
            self.add(
                "exceptions",
                "NO FEASIBLE REPLENISHMENT",
                str(day) + p + m,
                need,
                "No qualified supplier with weekly spare capacity",
            )
            return
        _, lead, cap, sid, site, qty, price, res, minutes, capacity = min(choices)
        self.minutes[res, day] += minutes
        self.next_po += 1
        po = f"SIM-{self.next_po:06}"
        due = day + lead * DAY
        self.add("purchases", po, p, m, sid, site, day, due, qty, price, "FORWARD")
        self.add(
            "replenishment",
            po,
            day,
            position,
            rop,
            cap,
            minutes,
            120000,
            capacity * 7 // 2,
        )
        actual = due + DAY * (self.rng.randint(2, 9) if self.rng.random() < 0.16 else 0)
        self.promises[k].append((due + DAY, po))
        self.remaining[po] = qty
        if actual <= END:
            self.receipt(
                k, po, 1, actual, qty, int(qty * self.rng.uniform(0, 0.035)), price, day
            )

    def mitigate(self, day, job, sku, k, gap, short):
        p, m = k
        choices = []
        for donor in self.coords:
            other = donor, m
            if other not in self.volumes or donor == p:
                continue
            km = ceil(distance(self.coords[p], self.coords[donor]) * 1.3 + 12)
            eta = day + DAY * (1 + ceil(km / 450))
            floor = (
                self.plan[other][0]
                + self.pending[other]
                + sum(self.demand[other][day + DAY * j] for j in range(1, 15))
            )
            usable = sum(n for exp, _, n in self.lots[other] if exp > eta)
            spare = max(0, usable - floor)
            if spare >= gap and self.lots[other][0][0] > eta and eta <= END:
                choices.append((100000 + km * 200, donor, eta, km, floor, spare))
        alt = self.sub.get((sku, m))
        if alt:
            other = p, alt
            spare = max(
                0, self.stock[other] - self.pending[other] - self.plan[other][0]
            )
            self.add(
                "options",
                short,
                "SUBSTITUTE",
                alt,
                spare,
                day + DAY,
                500 * gap,
                "TEST REQUIRED" if spare >= gap else "INSUFFICIENT",
            )
        valid = [c for c in self.caps[k] if c[5] >= str(day)]
        if valid:
            price, lead, cap, sid, _, _, minimum, pack, *_ = min(valid)
            qty = ceil(max(gap, minimum) / pack) * pack
            self.add(
                "options",
                short,
                "BACKUP QUOTE",
                sid,
                qty,
                day + DAY * (lead + 1),
                qty * price + 120000,
                "VERIFY CAPACITY",
            )
        self.add(
            "options",
            short,
            "RESCHEDULE",
            job,
            gap,
            day + DAY,
            None,
            "RETRY NEXT SHIFT",
        )
        if not choices or k in self.transferring:
            return
        cost, donor, eta, km, floor, spare = min(choices)
        self.next_transfer += 1
        ref = f"TR-{self.next_transfer:05}"
        self.add(
            "options", short, "TRANSFER", donor, spare, eta, cost, "SIMULATED DISPATCH"
        )
        self.add(
            "transfers",
            ref,
            donor,
            p,
            m,
            gap,
            day,
            eta,
            km,
            cost,
            floor,
            self.stock[donor, m],
        )
        self.take(day, (donor, m), gap, ref, (k, eta))
        self.transferring[k] = (eta, gap)

    def schedule(self, day):
        self.queue.extend(self.jobs[day])
        self.pending = Counter()
        for due, rank, job, sku, p, line, qty, margin, v in self.queue:
            for m, n in self.bom[sku].items():
                self.pending[p, m] += gross(qty * n)
        load = Counter()
        retained = []
        for due, rank, job, sku, p, line, qty, margin, v in sorted(
            self.queue, key=lambda r: (r[0], r[1], r[2])
        ):
            bom = self.bom[sku]
            start = load[line]
            planned = min(qty, max(0, (870 - start - 15) // 4))
            actual = planned
            gaps = []
            for m, n in bom.items():
                k = p, m
                if gross(planned * n) > self.stock[k]:
                    gaps.append((k, gross(planned * n) - self.stock[k]))
                    while actual and gross(actual * n) > self.stock[k]:
                        actual -= 1
            finish = start + (15 + actual * 4 if actual else 0)
            self.add(
                "operations",
                job,
                day,
                v + 1,
                line,
                start,
                finish,
                planned,
                actual,
                "MATERIAL" if gaps else "CAPACITY" if planned < qty else "OK",
            )
            load[line] = finish
            for m, n in bom.items():
                k = p, m
                want = gross(planned * n)
                used = gross(actual * n)
                self.add(
                    "reservations", job, day, m, want, min(want, self.stock[k]), used
                )
                if used:
                    self.add(
                        "consumption",
                        job,
                        day,
                        m,
                        actual * n,
                        used - actual * n,
                        used,
                        used * self.avg[k],
                    )
                    self.take(day, k, used, job)
                    self.used[k] += used
                    self.pending[k] -= gross(qty * n) - gross((qty - actual) * n)
            if actual:
                self.add("deliveries", job, day, actual)
                self.add("finished_movements", job, day, sku, p + "-FG", actual, actual)
            for k, gap in gaps:
                available = self.stock[k] + gross(actual * bom[k[1]])
                short = self.add(
                    "shortages",
                    None,
                    day,
                    job,
                    *k,
                    gap,
                    available,
                    available + gap,
                    qty - actual,
                    "INSUFFICIENT RELEASED STOCK",
                )
                if day >= CUT and v == 0:
                    self.mitigate(day, job, sku, k, gap, short)
            if actual < qty:
                if not v:
                    self.add(
                        "exposure",
                        job,
                        day,
                        qty - actual,
                        (qty - actual) * margin,
                        None,
                        None,
                        None,
                        int((qty - actual) * margin > 85000000),
                    )
                if (day - due).days < 21:
                    retained.append(
                        [due, rank, job, sku, p, line, qty - actual, margin, v + 1]
                    )
                else:
                    self.add(
                        "exceptions",
                        "UNRESOLVED JOB",
                        job,
                        qty - actual,
                        "21-day scheduling horizon exceeded. Review required.",
                    )
        self.queue = retained

    def run(self):
        self.transit = defaultdict(list)
        self.transferring = {}
        self.setup()
        print("Master and receipts", len(self.volumes), len(self.bom), flush=True)
        day = START
        while day <= END:
            if day.day == 1:
                self.review(day)
                if day.month == 1:
                    print(day, flush=True)
            self.used = Counter()
            for key, po, due, qty in self.po_events.pop(day, []):
                self.promises[key].append((due, po))
                self.remaining[po] = qty
            self.receive(day)
            self.transferring = {
                k: t for k, t in self.transferring.items() if t[0] > day
            }
            self.schedule(day)
            rows = []
            for k in self.volumes:
                demand = self.demand[k][day]
                self.history[k].append(demand)
                safety = self.plan[k][0]
                backlog = self.pending[k]
                receipts = Counter()
                if k in self.transferring:
                    eta, n = self.transferring[k]
                    receipts[eta] += n
                # Do not expose actual arrival dates or rejection quantities before receipt.
                self.promises[k] = [
                    (due, po)
                    for due, po in self.promises[k]
                    if due > day and self.remaining[po] > 0
                ]
                for due, po in self.promises[k]:
                    # The inspection hold is still outstanding until next-day release.
                    receipts[due] += self.remaining[po]
                if day >= CUT and day.weekday() == 0:
                    previous = len(self.promises[k])
                    self.replenish(
                        day,
                        k,
                        self.stock[k] + sum(receipts.values()) - backlog,
                        backlog,
                    )
                    if len(self.promises[k]) > previous:
                        due, po = self.promises[k][-1]
                        receipts[due] += self.remaining[po]
                if day.weekday() == 0:
                    horizon = [
                        day + DAY * j for j in range(1, min(14, (END - day).days) + 1)
                    ]
                    flows = [(d, receipts[d] - self.demand[k][d]) for d in horizon]
                    pos = self.stock[k] - backlog
                    self.add(
                        "projections",
                        day,
                        *k,
                        pos,
                        *projection(pos, safety, [(day, 0)] + flows),
                    )
                rows.append(
                    (
                        str(day),
                        *k,
                        self.stock[k],
                        self.hold[k],
                        self.avg[k],
                        demand,
                        self.used[k],
                        sum(receipts.values()),
                        backlog,
                        safety,
                    )
                )
            self.db.executemany(
                "INSERT INTO balances VALUES(?,?,?,?,?,?,?,?,?,?,?)", rows
            )
            day += DAY
        self.db.executescript((ROOT / "database/schema/phase3_reports.sql").read_text())
        self.stress()
        self.db.commit()

    def stress(self):
        """Independent paired scenarios, with identical starting conditions and other supply."""
        for r in read_rows("scenarios"):
            p, m = r["plant_id"], r["material_id"]
            day = date.fromisoformat(r["as_of_ist"])
            deadline = date.fromisoformat(r["delivery_deadline"]) + DAY
            revised = date.fromisoformat(r["incumbent_revised_arrival"]) + DAY
            n = r["units_to_source"]
            opening, safety = self.sql(
                "SELECT released-backlog,safety FROM balances WHERE day=? AND plant=? AND mat=?",
                (str(day), p, m),
            ).fetchone()
            mu = self.sql(
                "SELECT mean FROM planning WHERE plant=? AND mat=? AND day=?",
                (p, m, str(day.replace(day=1))),
            ).fetchone()[0]

            def scenario(eta):
                flows = [(day, 0)]
                for delta in range(1, max(15, (max(deadline, revised) - day).days + 1)):
                    t = day + DAY * delta
                    need = self.demand[p, m][t] if delta <= 14 else ceil(mu)
                    flows.append((t, (n if t == max(day + DAY, eta) else 0) - need))
                return projection(opening, safety, flows)

            baseline = scenario(deadline)
            late = scenario(revised)
            self.add(
                "benchmark_stress",
                r["po_id"],
                r["incumbent_supplier_id"],
                p,
                m,
                r["unit"],
                day,
                r["delivery_deadline"],
                r["incumbent_revised_arrival"],
                n,
                opening,
                safety,
                baseline[2],
                late[2],
                late[2] - baseline[2],
                late[1],
                late[0],
                "ISOLATED PO / NEXT DAY RELEASE / NO OTHER FUTURE SUPPLY",
            )


def build():
    with tempfile.TemporaryDirectory(dir=OUT) as temp:
        path = Path(temp) / "phase3.sqlite"
        src = sqlite3.connect(SOURCE.as_uri() + "?mode=ro", uri=True)
        db = sqlite3.connect(path)
        db.execute("PRAGMA journal_mode=OFF")
        db.execute("PRAGMA cache_size=-96000")
        try:
            Model(db, src).run()
        finally:
            src.close()
            db.close()
        if __package__:
            from .validate_phase3 import publish
        else:
            from validate_phase3 import publish
        publish(path, Path(temp))
        path.replace(OUT / "synthetic_phase3.sqlite")
        for export in Path(temp).glob("*.csv"):
            export.replace(OUT / export.name)
        (Path(temp) / "validation.json").replace(OUT / "validation.json")


if __name__ == "__main__":
    OUT.mkdir(exist_ok=True)
    build()
