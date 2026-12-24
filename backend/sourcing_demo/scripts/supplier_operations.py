"""Phase 2C–2G, 2I and 2J. Synthetic operating assumptions, separate from benchmark answers."""

from collections import defaultdict
from datetime import date, timedelta
from random import Random
from statistics import median

SCHEMA = """
CREATE TABLE financials(supplier_id TEXT REFERENCES suppliers, period_end TEXT, available_on TEXT,
 currency TEXT, revenue INTEGER, expenses INTEGER, interest INTEGER, tax INTEGER, profit INTEGER,
 cash INTEGER, receivables INTEGER, inventory INTEGER, current_assets INTEGER,
 payables INTEGER, current_liabilities INTEGER, debt INTEGER, equity INTEGER, assets INTEGER,
 liabilities INTEGER, operating_cash_flow INTEGER, credit_limit INTEGER, credit_used INTEGER,
 PRIMARY KEY(supplier_id,period_end),CHECK(assets=liabilities+equity),
 CHECK(revenue=expenses+interest+tax+profit),CHECK(credit_used<=credit_limit),
 CHECK(current_assets=cash+receivables+inventory),CHECK(available_on>period_end));
CREATE VIEW financial_indicators AS SELECT supplier_id,period_end,available_on,currency,
 round(1.0*current_assets/current_liabilities,3) AS current_ratio,
 round(1.0*debt/equity,3) AS debt_to_equity, round(100.0*profit/revenue,2) AS margin_pct,
 current_assets-current_liabilities AS working_capital, round(100.0*credit_used/credit_limit,2) AS credit_pct,
 round(100.0*revenue/lag(revenue,4) OVER(PARTITION BY supplier_id ORDER BY period_end)-100,2) AS yoy_pct
 FROM financials;
CREATE TABLE resources(resource TEXT PRIMARY KEY,site TEXT REFERENCES facilities,kind TEXT,
 machines INTEGER, availability_pct INTEGER, performance_pct INTEGER, yield_pct INTEGER,
 daily_minutes INTEGER, CHECK(daily_minutes>0));
CREATE TABLE materials(material_id TEXT PRIMARY KEY,name TEXT,unit TEXT,reference_paise INTEGER,
 required_certificate TEXT);
CREATE TABLE commercial_terms(supplier_id TEXT PRIMARY KEY REFERENCES suppliers, buyer TEXT,
 since TEXT, payment_days INTEGER, discount_bp INTEGER, reservation_pct INTEGER, advance_pct INTEGER);
CREATE TABLE certificates(certificate TEXT PRIMARY KEY,site TEXT REFERENCES facilities, scope TEXT,
 valid_from TEXT, valid_to TEXT, status TEXT, UNIQUE(site,scope));
CREATE TABLE capabilities(capability INTEGER PRIMARY KEY,resource TEXT REFERENCES resources,
 material_id TEXT REFERENCES materials, plant_id TEXT REFERENCES buyer_plants,
 approved_from TEXT, approved_until TEXT, minimum_qty INTEGER, pack INTEGER,
 seconds_per_unit INTEGER, changeover_min INTEGER, expedited_pct INTEGER,
 UNIQUE(resource,material_id,plant_id));
CREATE TABLE benchmark_links(po_id TEXT PRIMARY KEY, capability INTEGER REFERENCES capabilities,
 contract TEXT, version TEXT, order_date TEXT, ordered INTEGER, deadline TEXT, source TEXT);
CREATE TABLE benchmark_quotes(scenario_id TEXT,quote_id TEXT,capability INTEGER REFERENCES capabilities,
 observed TEXT, valid_until TEXT, price_paise INTEGER, confirmed INTEGER, service TEXT,
 PRIMARY KEY(scenario_id,quote_id));
CREATE TABLE price_tiers(capability INTEGER REFERENCES capabilities,minimum INTEGER,discount_bp INTEGER,
 PRIMARY KEY(capability,minimum));
CREATE TABLE dependencies(direct_id TEXT REFERENCES suppliers, upstream_id TEXT REFERENCES suppliers,
 input_category TEXT, share_pct INTEGER, buffer_days INTEGER, switching_days INTEGER, switch_cost_paise INTEGER,
 PRIMARY KEY(direct_id,upstream_id),CHECK(direct_id!=upstream_id));
CREATE VIEW common_inputs AS SELECT a.direct_id AS supplier_a,b.direct_id AS supplier_b,
 a.upstream_id,a.input_category FROM dependencies a JOIN dependencies b USING(upstream_id)
 WHERE a.direct_id<b.direct_id;
CREATE VIEW eligibility AS SELECT capability,supplier_id,material_id,plant_id,facilities.site AS site,resource,kind,
 approved_from,approved_until,certificate,valid_from,valid_to,status,
 CASE WHEN approved_from IS NULL THEN 'UNKNOWN APPROVAL'
 WHEN certificate IS NULL THEN 'MISSING CERTIFICATE' WHEN status!='ISSUED' THEN 'REVIEW'
 WHEN max(approved_from,valid_from)>'2026-12-31' THEN 'FUTURE'
 WHEN min(approved_until,valid_to)<'2026-12-31' THEN 'EXPIRED' ELSE 'ELIGIBLE' END AS snapshot_status
 FROM capabilities JOIN resources USING(resource) JOIN facilities USING(site)
 JOIN materials USING(material_id) LEFT JOIN certificates ON certificates.site=facilities.site
 AND certificates.scope=materials.required_certificate;
"""


def financials(db, seed):
    # Local minor units per employee per quarter, illustrative scale only.
    scale = {
        "INR": 90000000,
        "USD": 4500000,
        "EUR": 4100000,
        "JPY": 4800000,
        "MYR": 9000000,
    }
    for sid, n, currency in db.execute(
        "SELECT supplier_id,employee_count,base_currency FROM suppliers ORDER BY 1"
    ):
        rng = Random(f"finance-{seed}-{sid}")
        base = round(n * scale[currency] * rng.uniform(0.65, 1.4))
        margin = rng.uniform(0.03, 0.17)
        stress = rng.choice([0, 0, 0, 0, 1])
        equity = round(base * rng.uniform(0.7, 1.8))
        working = 0
        for q in range(12):
            month = (q % 4 + 1) * 3
            end = date(2024 + q // 4 + month // 12, month % 12 + 1, 1) - timedelta(
                days=1
            )
            pressure = stress * max(0, q - 5) / 6
            sales = round(
                base * (1 + 0.012 * q - 0.27 * pressure) * rng.uniform(0.90, 1.10)
            )
            expenses = round(
                sales * (1 - margin + 0.16 * pressure + rng.uniform(-0.03, 0.03))
            )
            debt = round(base * (0.35 + 0.7 * pressure))
            interest = debt // 40
            tax = max(0, (sales - expenses - interest) // 4)
            profit = sales - expenses - interest - tax
            equity += profit - max(0, profit // 2)
            cash = round(base * (0.27 - 0.22 * pressure))
            ar = round(sales * (0.32 + 0.24 * pressure))
            stock = sales // 5
            ap = round(sales * (0.23 + 0.15 * pressure))
            current = cash + ar + stock
            liabilities = ap + debt
            limit = base // 2
            used = round(limit * (0.34 + 0.62 * pressure))
            net = ar + stock - ap
            flow = profit - (net - working) if q else profit
            working = net
            db.execute(
                "INSERT INTO financials VALUES(" + ",".join(["?"] * 22) + ")",
                (
                    sid,
                    str(end),
                    str(end + timedelta(days=30)),
                    currency,
                    sales,
                    expenses,
                    interest,
                    tax,
                    profit,
                    cash,
                    ar,
                    stock,
                    current,
                    ap,
                    ap + used,
                    debt,
                    equity,
                    liabilities + equity,
                    liabilities,
                    flow,
                    limit,
                    used,
                ),
            )


def create(db, seed, cases, offers):
    db.executescript(SCHEMA)
    financials(db, seed)
    rng = Random(f"resources-{seed}")
    sites = defaultdict(list)
    for (
        site,
        sid,
        fn,
        people,
        shifts,
        minutes,
        rest,
        maint,
        days,
    ) in db.execute("""SELECT site,supplier_id,function,
        employees,shifts,shift_minutes,break_minutes,maintenance_min_week,days_per_week
        FROM facilities JOIN schedules USING(site) ORDER BY site"""):
        if (
            fn == "office"
            and db.execute(
                "SELECT supplier_type FROM suppliers WHERE supplier_id=?", (sid,)
            ).fetchone()[0]
            != "Trader"
        ):
            continue
        kind = {"plant": "production", "warehouse": "dispatch", "office": "brokerage"}[
            fn
        ]
        sites[sid].append((kind, site))
        machines = max(1, people // rng.randint(5, 10)) if fn == "plant" else 0
        a, b, y = (
            [rng.randint(low, high) for low, high in [(84, 97), (82, 98), (94, 100)]]
            if machines
            else (100, 100, 100)
        )
        usable = (
            (shifts * (minutes - rest) - maint // days)
            * max(1, machines)
            * a
            * b
            * y
            // 1000000
        )
        db.execute(
            "INSERT INTO resources VALUES(?,?,?,?,?,?,?,?)",
            ("R-" + site, site, kind, machines, a, b, y, usable),
        )
        db.execute(
            "INSERT INTO certificates VALUES(?,?,?,?,?,?)",
            (
                "CERT-" + site,
                site,
                "QMS" if machines else "TRADE",
                "2024-01-01",
                rng.choice(["2026-09-30", "2027-12-31", "2028-12-31"]),
                "ISSUED",
            ),
        )
    direct = {}
    upstream = defaultdict(list)
    for (
        sid,
        sector,
        category,
        start,
    ) in db.execute("""SELECT supplier_id,industry_sector,business_category,
            onboarding_date FROM suppliers ORDER BY supplier_id"""):
        if start:
            direct[sid] = start, sector
            db.execute(
                "INSERT INTO commercial_terms VALUES(?,?,?,?,?,?,?)",
                (
                    sid,
                    "BUYER-01",
                    start,
                    rng.choice([30, 45, 60]),
                    min(800, (2026 - int(start[:4])) * 35),
                    rng.choice([0, 5, 10]),
                    0,
                ),
            )
        else:
            upstream[sector].append((sid, category))
    for sid, (_, sector) in direct.items():
        category = rng.choice(upstream[sector])[1]
        choices = [u for u, c in upstream[sector] if c == category]
        shares = (
            rng.choice([[100], [70, 30], [50, 30, 20]]) if len(choices) >= 3 else [100]
        )
        for up, pct in zip(rng.sample(choices, len(shares)), shares, strict=True):
            db.execute(
                "INSERT INTO dependencies VALUES(?,?,?,?,?,?,?)",
                (
                    sid,
                    up,
                    category,
                    pct,
                    rng.randint(3, 21),
                    rng.randint(7, 35),
                    rng.randint(2, 60) * 1000000,
                ),
            )
    prices = defaultdict(list)
    for o in offers:
        prices[o["material_id"]].append(o["unit_price_paise"])

    def key(r, field):
        return r[field], r["material_id"], r["plant_id"]

    quantities = defaultdict(list)
    for case in cases:
        quantities[key(case, "incumbent_supplier_id")].append(case["ordered_units"])
    incumbent = set(quantities)
    keys = incumbent | {key(o, "supplier_id") for o in offers}
    ids = {}
    for c in cases:
        m = c["material_id"]
        db.execute(
            "INSERT OR IGNORE INTO materials VALUES(?,?,?,?,?)",
            (m, c["material_name"], c["unit"], round(median(prices[m])), "QMS"),
        )
    for i, (sid, m, p) in enumerate(sorted(keys), 1):
        ids[sid, m, p] = i
        pool = sites[sid]
        primary = (
            [x for x in pool if x[0] == "production"]
            or [x for x in pool if x[0] == "dispatch"]
            or pool
        )
        kind, site = rng.choice(primary)
        if kind != "production":
            # Commercial vendors need a distribution quality record for this simulated policy.
            db.execute("UPDATE certificates SET scope='QMS' WHERE site=?", (site,))
        start = max("2024-01-01", direct[sid][0])
        until = rng.choice(["2026-10-31", "2027-12-31", "2028-12-31"])
        if (sid, m, p) in incumbent:
            until = "2027-12-31"
            db.execute(
                "UPDATE certificates SET valid_to='2027-12-31' WHERE site=? AND valid_to<'2027-12-31'",
                (site,),
            )
        elif rng.random() < 0.07:
            start = until = None
        pack = rng.choice(
            [
                pack
                for pack in (1, 5, 10)
                if all(
                    q >= 5 * pack and q % pack == 0
                    for q in quantities.get((sid, m, p), ())
                )
            ]
        )
        db.execute(
            "INSERT INTO capabilities VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (
                i,
                "R-" + site,
                m,
                p,
                start,
                until,
                pack * 5,
                pack,
                rng.randint(2, 45) if kind == "production" else 1,
                rng.randint(10, 45),
                rng.choice([10, 15, 20]),
            ),
        )
        db.executemany(
            "INSERT INTO price_tiers VALUES(?,?,?)",
            [(i, pack * 5, 0), (i, pack * 50, 250), (i, pack * 100, 500)],
        )
    for c in cases:
        db.execute(
            "INSERT INTO benchmark_links VALUES(?,?,?,?,?,?,?,?)",
            (
                c["po_id"],
                ids[key(c, "incumbent_supplier_id")],
                c["contract_id"],
                c["agreement_version"],
                c["order_date"],
                c["ordered_units"],
                c["delivery_deadline"],
                "SYNTHETIC SCENARIO / MODELED SITE",
            ),
        )
    for o in offers:
        db.execute(
            "INSERT INTO benchmark_quotes VALUES(?,?,?,?,?,?,?,?)",
            (
                o["scenario_id"],
                o["quote_id"],
                ids[key(o, "supplier_id")],
                o["observed_on"],
                o["source_quote_valid_until"],
                o["unit_price_paise"],
                o["confirmed_units"],
                o["service_status"],
            ),
        )
    # Missing evidence is distinct from a known expiry. Protect original incumbents.
    candidates = db.execute("""SELECT DISTINCT site FROM eligibility
        EXCEPT SELECT site FROM benchmark_links JOIN eligibility USING(capability) ORDER BY site""").fetchall()
    for (site,) in candidates:
        if rng.random() < 0.08:
            db.execute("DELETE FROM certificates WHERE site=?", (site,))
    db.commit()


def transfer_qualifications(db, seed):
    """Alternate factories are screened separately from the default fulfillment site."""
    rng = Random(f"transfer-{seed}")
    for (
        capability,
        destination,
    ) in db.execute("""SELECT capability,destination FROM transfer_options
        JOIN eligibility ON site=origin ORDER BY capability,destination"""):
        compatible = rng.random() < 0.62
        approved = compatible and rng.random() < 0.65
        db.execute(
            "INSERT INTO transfer_qualifications VALUES(?,?,?,?,?,?,?)",
            (
                capability,
                destination,
                compatible,
                rng.randint(0, 24) if compatible else None,
                "2026-01-01" if approved else None,
                "2027-01-01" if approved else None,
                rng.randint(20, 200) * 100000 if compatible else None,
            ),
        )
