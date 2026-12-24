"""Phase 11 synthetic point-in-time training, offline only."""

import argparse
import json
import time
import os
from contextlib import closing

for k in ["OMP_NUM_THREADS", "MKL_NUM_THREADS", "OPENBLAS_NUM_THREADS"]:
    os.environ[k] = "2"
import numpy as np
import pandas as pd
import sklearn
import joblib
from sklearn.metrics import (
    average_precision_score,
    brier_score_loss,
    mean_absolute_error,
    roc_auc_score,
    mean_pinball_loss,
)
from sklearn.ensemble import (
    HistGradientBoostingClassifier as HGC,
    HistGradientBoostingRegressor as HGR,
    RandomForestClassifier,
    IsolationForest,
)
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline
from sklearn.impute import SimpleImputer
from sklearn.preprocessing import StandardScaler
from sklearn.inspection import permutation_importance
from threadpoolctl import threadpool_limits

if __package__:
    from . import phase10 as previous
else:
    import phase10 as previous
ROOT = previous.ROOT
OUT = ROOT / "outputs/phase11"
ART = ROOT / "models/artifacts/phase11"
REPORT = ROOT / "evaluation/reports/phase11"
DB = "synthetic_phase11.sqlite"
SEED = 110


def hashes():
    h = previous.inputs()
    m = json.loads((previous.OUT / "validation.json").read_text())
    name = previous.DB
    value = previous.kb.p.digest(previous.OUT / name)
    if m["inputs"] != h or m["status"] != "PASS" or m["sha256"][name] != value:
        raise ValueError("Phase 10 mismatch")
    return {**h, name: value}


def connect(read=False):
    d = previous.directory.connect(OUT / DB, read, False)
    k = previous.kb
    for alias, m in [
        ("src", k.prev.prev.prev.prior),
        ("s6", k.prev.prev.prev),
        ("fin", k.prev.prev),
        ("d8", k.prev),
        ("k", k),
    ]:
        d.execute(f"attach ? as {alias}", ((m.OUT / m.DB).as_uri() + "?mode=ro",))
    d.execute("attach ? as ten", ((previous.OUT / previous.DB).as_uri() + "?mode=ro",))
    return d


def require(ok, msg):
    if not ok:
        raise ValueError(msg)


def sql1():
    return (
        (ROOT / "database/schema/phase11_1.sql")
        .read_text(encoding="utf-8-sig")
        .split("-- VALIDATE")
    )


def validate(d, n):
    for sql in sql1()[1].strip().rstrip(";").split(";"):
        row = d.execute(sql).fetchone()
        require(not row, (sql, tuple(row) if row else None))
    for i in range(1, n + 1):
        require(d.execute("select 1 from stages where batch=?", (i,)).fetchone(), i)
    if n >= 2:
        checks(d, n)
    if n >= 3:
        validate_windows(d)


def stage(n):
    OUT.mkdir(parents=True, exist_ok=True)
    with closing(connect()) as d, threadpool_limits(limits=2):
        if n == 1:
            d.executescript("BEGIN;" + sql1()[0])
            d.execute("create table stages(batch INTEGER PRIMARY KEY)")
            d.execute(
                "insert into metadata values('SYNTHETIC',?,?)",
                (json.dumps(hashes(), sort_keys=True), SEED),
            )
            initial(d)
        else:
            validate(d, n - 1)
            require(
                d.execute("select max(batch) from stages").fetchone()[0] == n - 1,
                "Run batches in order",
            )
            d.execute("BEGIN")
            globals()[
                ["", "", "supplier", "inventory", "finance", "diagnostics", "finish"][n]
            ](d)
        d.execute("insert into stages values(?)", (n,))
        validate(d, n)
        d.commit()
        print("PASS", n, flush=True)


def initial(d):
    d.execute(
        "create table audit(source,field,observations,missing,distinct_values,minimum,maximum)"
    )
    for table in ["orders", "financial", "p3.jobs", "s6.outcomes", "src.outcomes"]:
        for field in [
            x[0] for x in d.execute("select * from " + table + " limit 0").description
        ]:
            d.execute(
                f'insert into audit select ?,?,count(*),sum("{field}" is null),count(distinct "{field}"),min("{field}"),max("{field}") from '
                + table,
                (table, field),
            )
    d.execute(
        "create table registry(model TEXT PRIMARY KEY,target,features,task,algorithm,train_n,val_n,cal_n,test_n,stress_n,calibration,threshold,status,artifact_hash)"
    )
    d.execute(
        "create table scores(model,split,algorithm,n,primary_metric,value,auc,brier,precision,recall,bias,wape)"
    )
    d.execute(
        "create table predictions(model,id,day,maturity,split,actual,forecast,baseline,upper,primary key(model,id,day))"
    )
    d.execute(
        "create table features(model,feature,missing_train,unique_train,importance,primary key(model,feature))"
    )
    d.execute("create table calibration(model,bin,n,predicted,observed)")
    d.execute("create table stress_tests(model,cohort,n,metric,value)")
    d.execute("create table pending(model,reason)")
    d.execute(
        "insert into pending values('Realized financial loss','No realized loss labels'),('Default','No verified defaults'),('Downtime hours','Material operations have no measured interruption duration')"
    )
    require(
        d.execute("select count(actual_loss) from src.outcomes").fetchone()[0] == 0,
        "Recheck loss eligibility",
    )


def split(day, maturity):
    if pd.isna(maturity):
        return "CENSORED"
    for end, label in [
        ("2026-01-01", "train"),
        ("2026-04-01", "validation"),
        ("2026-07-01", "calibration"),
        ("2027-01-01", "test"),
        ("2027-07-01", "stress"),
    ]:
        if day < end:
            return label if maturity < end else "PURGED"
    return "CENSORED"


def logmetric(d, name, part, alg, y, p, clf, threshold=0.5):
    if not len(y):
        return
    precision = recall = auc = brier = bias = wape = None
    if clf:
        metric = "AP"
        val = average_precision_score(y, p) if y.sum() else 0.0
        auc = roc_auc_score(y, p) if len(np.unique(y)) > 1 else None
        brier = brier_score_loss(y, p)
        flags = p >= threshold
        precision = float(y[flags].mean()) if flags.any() else None
        recall = float(flags[y == 1].mean()) if y.sum() else None
    else:
        metric = "MAE"
        val = mean_absolute_error(y, p)
        bias = float((p - y).mean())
        if y.sum():
            wape = float(abs(p - y).sum() / y.sum())
    d.execute(
        "insert into scores values(?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            name,
            part,
            alg,
            len(y),
            metric,
            float(val),
            auc,
            brier,
            precision,
            recall,
            bias,
            wape,
        ),
    )


def estimate(bundle, X):
    model = bundle["model"]
    if not bundle["clf"]:
        return np.maximum(0, model.predict(X))
    v = model.predict_proba(X)[:, 1]
    if bundle.get("calibrator") is not None:
        v = bundle["calibrator"].predict_proba(v[:, None])[:, 1]
    return v


def save(d, name, bundle, meta):
    ART.mkdir(parents=True, exist_ok=True)
    path = ART / (name + ".joblib")
    joblib.dump(bundle, path, compress=3)
    d.execute(
        "insert into registry values(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (name, *meta, previous.kb.p.digest(path)),
    )


def fit(d, name, frame, features, target, base, clf=True, quantile=False):
    cols = features.split()
    require(
        not set(cols)
        & {
            target,
            "actual",
            "completed",
            "contract_due",
            "maturity",
            "duration",
            "late",
            "status",
        },
        "Leakage",
    )
    a = frame.copy()
    a["split"] = [
        split(mature if name == "M5" else day, mature)
        for day, mature in zip(a.day, a.maturity)
    ]
    a = a[a[target].notna()].reset_index(drop=True)
    X = a[cols].astype(float).replace([np.inf, -np.inf], np.nan)
    y = a[target].to_numpy(dtype=int if clf else float)
    b = a[base].to_numpy(float)
    masks = {
        s: (a.split == s).to_numpy()
        for s in ["train", "validation", "calibration", "test", "stress"]
    }
    tr, va, ca, te, st = masks.values()
    require(tr.sum() > 10 and va.any() and te.any(), (name, a.split.value_counts()))
    candidates = {}
    if clf:
        candidates["logistic"] = make_pipeline(
            SimpleImputer(strategy="median", add_indicator=True),
            StandardScaler(),
            LogisticRegression(max_iter=500, random_state=SEED),
        )
        if name == "M1":
            candidates["forest"] = make_pipeline(
                SimpleImputer(),
                RandomForestClassifier(
                    n_estimators=50,
                    max_depth=9,
                    min_samples_leaf=25,
                    n_jobs=2,
                    random_state=SEED,
                ),
            )
    for size in (7, 15):
        if name != "M7":
            candidates["boost" + str(size)] = (HGC if clf else HGR)(
                max_iter=55,
                max_leaf_nodes=size,
                min_samples_leaf=35,
                early_stopping=False,
                random_state=SEED,
                **({} if clf else {"loss": "absolute_error"}),
            )
    loss = brier_score_loss if clf else mean_absolute_error
    logmetric(d, name, "validation", "baseline", y[va], b[va], clf)
    best = None
    for alg, model in candidates.items():
        model.fit(X[tr], y[tr])
        bundle = {
            "model": model,
            "clf": clf,
            "columns": cols,
            "algorithm": alg,
            "name": name,
            "sklearn": sklearn.__version__,
        }
        v = estimate(bundle, X[va])
        logmetric(d, name, "validation", alg, y[va], v, clf)
        candidate = (loss(y[va], v), alg, bundle)
        if best is None or candidate[0] < best[0]:
            best = candidate
    _, alg, bundle = best
    calibrated = "none"
    if clf and ca.sum() >= 100 and len(np.unique(y[ca])) == 2:
        scores = estimate(bundle, X[ca])[:, None]
        cal = LogisticRegression(C=10).fit(scores, y[ca])
        if cal.coef_[0, 0] > 0 and loss(y[ca], cal.predict_proba(scores)[:, 1]) < loss(
            y[ca], scores[:, 0]
        ):
            bundle["calibrator"] = cal
            calibrated = "sigmoid"
    threshold = float(y[tr].mean()) if clf else None
    bundle["threshold"] = threshold
    pred = estimate(bundle, X)
    upper = np.full(len(a), np.nan)
    if quantile:
        q = HGR(
            loss="quantile",
            quantile=0.9,
            max_iter=55,
            max_leaf_nodes=7,
            early_stopping=False,
            random_state=SEED,
        ).fit(X[tr], y[tr])
        bundle["q90"] = q
        upper = np.maximum(pred, q.predict(X))
        d.execute(
            "insert into stress_tests values(?,?,?,?,?)",
            (
                name,
                "test",
                int(te.sum()),
                "q90_coverage",
                float((y[te] <= upper[te]).mean()),
            ),
        )
        d.execute(
            "insert into stress_tests values(?,?,?,?,?)",
            (
                name,
                "test",
                int(te.sum()),
                "pinball90",
                mean_pinball_loss(y[te], upper[te], alpha=0.9),
            ),
        )
    for part in ["test", "stress"]:
        m = masks[part]
        if not m.any():
            continue
        for label, values in [("baseline", b), (alg, pred)]:
            logmetric(d, name, part, label, y[m], values[m], clf, threshold)
        sub = a[m][["id", "day", "maturity", "split"]].copy()
        sub["y"] = y[m]
        sub["pred"] = pred[m]
        sub["b"] = b[m]
        sub["upper"] = upper[m]
        d.executemany(
            "insert into predictions values(?,?,?,?,?,?,?,?,?)",
            ((name, *row) for row in sub.itertuples(index=False, name=None)),
        )
    if clf:
        for i in range(10):
            mask = te & (np.minimum(9, (pred * 10).astype(int)) == i)
            if mask.any():
                d.execute(
                    "insert into calibration values(?,?,?,?,?)",
                    (
                        name,
                        i,
                        int(mask.sum()),
                        float(pred[mask].mean()),
                        float(y[mask].mean()),
                    ),
                )
    # Importance is measured on validation without fitting on the holdout.
    idx = np.flatnonzero(va)[:2000]
    importance = permutation_importance(
        bundle["model"],
        X.iloc[idx],
        y[idx],
        scoring="neg_brier_score" if clf else "neg_mean_absolute_error",
        n_repeats=2,
        random_state=SEED,
    ).importances_mean
    for col, imp in zip(cols, importance):
        d.execute(
            "insert into features values(?,?,?,?,?)",
            (
                name,
                col,
                int(X.loc[tr, col].isna().sum()),
                int(X.loc[tr, col].nunique()),
                float(imp),
            ),
        )
    status = (
        "EXPERIMENTAL"
        if name == "M7" or te.sum() < 100
        else "CHALLENGER"
        if loss(y[te], pred[te]) < loss(y[te], b[te])
        else "KEEP_BASELINE"
    )
    save(
        d,
        name,
        bundle,
        [
            target,
            features,
            "binary" if clf else "median",
            alg,
            *[int(m.sum()) for m in masks.values()],
            calibrated,
            threshold,
            status,
        ],
    )
    print(
        name,
        alg,
        status,
        "test",
        int(te.sum()),
        "loss",
        round(loss(y[te], pred[te]), 4),
        "baseline",
        round(loss(y[te], b[te]), 4),
        flush=True,
    )
    return bundle


PO_COLS = "qty paise amount lead month km transit moq pack seconds samples late90 delay90 late30 lead90 size_ratio liquidity leverage profit_margin cash_ratio grace rate cap_bp"


def orders(d):
    a = pd.read_sql_query("select * from orders order by day,id", d)
    a["maturity"] = a.due
    train = a.due < "2026-01-01"
    a["prior"] = a.late90.fillna(a.loc[train, "late"].mean())
    a["median"] = a.loc[
        (a.completed < "2026-01-01") & (a.duration > 0), "duration"
    ].median()
    return a


def supplier(d):
    a = orders(d)
    fit(d, "M1", a, PO_COLS, "late", "prior")
    late = a[a.duration > 0].copy()
    late["maturity"] = late.completed
    fit(d, "M2", late, PO_COLS, "duration", "median", False, True)
    d.execute("""create table supplier_outlook as select o.sid,substr(p.day,1,7) month,p.split,count(*) n,avg(p.forecast) predicted_late_rate,sum(p.forecast) expected_late_orders,sum(p.forecast*o.qty*o.paise) weighted_order_value
 from predictions p join orders o on p.id=o.id where p.model='M1' group by 1,2,3""")
    d.execute("""create table dependencies as with zones as (select zone_id,count(distinct supplier_id) suppliers from p2.facilities group by zone_id),
 network as (select direct_id,count(distinct upstream_id) upstream,max(share_pct) concentration from p2.dependencies group by direct_id)
 select f.site,f.supplier_id,f.zone_id,z.suppliers,n.upstream,n.concentration from p2.facilities f join zones z using(zone_id) left join network n on n.direct_id=f.supplier_id""")


def checks(d, n):
    expected = {2: 2, 3: 9, 4: 11, 5: 13, 6: 13}[n]
    require(
        d.execute("select count(*) from registry").fetchone()[0] == expected,
        "model count",
    )
    require(
        not d.execute(
            """select 1 from predictions where (split='test' and ((case when model='M5' then maturity else day end)<'2026-07-01' or maturity>='2027')) or (split='stress' and (case when model='M5' then maturity else day end)<'2027') or forecast is null or actual is null or forecast<0 limit 1"""
        ).fetchone(),
        "prediction boundary",
    )
    require(
        not d.execute(
            "select 1 from predictions join registry using(model) where task='binary' and forecast>1 limit 1"
        ).fetchone(),
        "probability range",
    )
    require(
        d.execute("select count(*) from dependencies").fetchone()[0] == 2026, "sites"
    )


def validate_windows(d):
    for h in [7, 14, 30]:
        for plant, mat, day, total, gap in d.execute(
            f"select plant,mat,day,demand{h},gap{h} from windows where end{h} is not null and rowid%997=0"
        ):
            got = d.execute(
                """with recursive days(n) as (values(1) union all select n+1 from days where n<?)
   select count(*),sum(required),max(backlog>released) from days cross join p3.balances b on b.day=date(?,'+'||n||' days') and b.plant=? and b.mat=?""",
                (h, day, plant, mat),
            ).fetchone()
            require(tuple(got) == (h, total, gap), "Window mismatch")
    require(
        d.execute(
            "select count(*) from buffers where upper<forecast or indicative_order<0"
        ).fetchone()[0]
        == 0,
        "buffer",
    )


def inventory(d):
    d.execute("""create table weekly as select b.day,b.plant,b.mat,b.released,b.hold,b.open_supply,b.backlog,b.safety,p.stockout,p.peak_gap,p.position,m.unit
 from p3.projections p join p3.balances b using(day,plant,mat) join p3.materials m using(mat) where p.day>='2024-04-01'""")
    d.execute("create unique index weekly_id on weekly(plant,mat,day)")
    d.execute(
        "create table windows(plant,mat,day,last7,last14,last30,last90,zero28,lag7,peak28,demand7,gap7,end7,demand14,gap14,end14,demand30,gap30,end30,primary key(plant,mat,day))"
    )
    import itertools

    cursor = d.execute(
        "select plant,mat,day,required,backlog>released from p3.balances order by plant,mat,day"
    )
    for (plant, mat), rows in itertools.groupby(cursor, lambda r: tuple(r[:2])):
        data = list(rows)
        days = [x[2] for x in data]
        require(
            (pd.Timestamp(days[-1]) - pd.Timestamp(days[0])).days
            == len(days) - 1
            == 1276,
            "noncontiguous",
        )
        demand = np.array([x[3] for x in data])
        gap = np.array([x[4] for x in data])
        total = np.r_[0, demand.cumsum()]
        records = []
        for j in range(91, len(days), 7):
            end = j + 1
            vals = [int(total[end] - total[end - h]) for h in (7, 14, 30, 90)]
            vals.extend(
                [
                    float((demand[end - 28 : end] == 0).mean()),
                    int(demand[j - 7]),
                    int(demand[end - 28 : end].max()),
                ]
            )
            for h in (7, 14, 30):
                vals.extend(
                    [
                        int(total[end + h] - total[end]),
                        int(gap[end : end + h].max()),
                        days[j + h],
                    ]
                    if end + h <= len(days)
                    else [None, None, None]
                )
            records.append((plant, mat, days[j], *vals))
        d.executemany("insert into windows values(" + ",".join("?" * 19) + ")", records)
    print("Weekly features built", flush=True)
    a = pd.read_sql_query(
        "select * from weekly join windows using(plant,mat,day) order by day,plant,mat",
        d,
    )
    require(
        len(a) > 120000 and not a.duplicated(["day", "plant", "mat"]).any(),
        "weekly history",
    )
    a["id"] = a.plant + "/" + a.mat
    a["month"] = pd.to_datetime(a.day).dt.month
    a["ratio"] = a.last7 / (1 + a.last30)
    a["deficit"] = a.backlog - a.released
    a["kg"] = (a.unit == "kg").astype(int)
    cols = "last7 last14 last30 last90 zero28 lag7 peak28 ratio month kg"
    for h in (7, 14, 30):
        a["maturity"] = a["end" + str(h)]
        a["seasonal"] = a.last7 * h / 7
        a["average"] = a.last30 * h / 30
        train = (a.day >= "2026-01") & (a.maturity < "2026-04")
        target = "demand" + str(h)
        base = min(
            ["seasonal", "average"],
            key=lambda f: mean_absolute_error(a.loc[train, target], a.loc[train, f]),
        )
        fit(d, "M3_" + str(h), a, cols, target, base, False, h == 7)
        a["stock_rule"] = (
            ((a.stockout.notna()) & (a.stockout <= a.maturity)).astype(float)
            if h <= 14
            else (a.deficit + a.average > a.open_supply).astype(float)
        )
        fit(
            d,
            "M4_" + str(h),
            a,
            cols + " deficit released hold open_supply backlog safety stock_rule",
            "gap" + str(h),
            "stock_rule",
        )
    d.execute("create index weekly_key on weekly(plant||'/'||mat,day)")
    d.create_function("ceil", 1, lambda x: int(np.ceil(x)))
    d.execute(
        """create table buffers as select p.id,p.day,w.unit,w.safety,p.forecast,p.upper,
 max(0,ceil(p.upper)-p.forecast) buffer_7d,ceil(p.upper) review_level_7d,
 max(0,ceil(p.upper)-w.position-w.open_supply) indicative_order,p.actual,p.split from predictions p join weekly w on w.plant||'/'||w.mat=p.id and w.day=p.day where p.model='M3_7'""".replace(
            "join weekly w", "join weekly w"
        )
    )
    d.execute("""create table jobs as with stalls as (select job,min(day) first_stall from p3.operations where reason='MATERIAL' group by job)
 select j.job id,date(j.planned,'-1 day') day,j.planned maturity,j.qty,count(*) components,
 sum(b.released<r.gross) insufficient,sum(b.released-b.backlog<r.gross) under_pressure,
 min(b.released*1.0/r.gross) cover,min((b.released+b.open_supply)*1.0/r.gross) inbound_cover,
 sum(b.hold>0) held,max(b.released<r.gross) rule,coalesce(s.first_stall=j.planned,0) stall
 from p3.jobs j join p3.requirements r using(job) join p3.lines l on l.line=j.line
 join p3.balances b on b.day=date(j.planned,'-1 day') and b.mat=r.mat and b.plant=l.plant
 left join stalls s on s.job=j.job group by j.job""")
    jobs = pd.read_sql_query("select * from jobs order by day,id", d)
    fit(
        d,
        "M6",
        jobs,
        "qty components insufficient under_pressure cover inbound_cover held",
        "stall",
        "rule",
    )


def load_model(d, name):
    path = ART / (name + ".joblib")
    expected = d.execute(
        "select artifact_hash from registry where model=?", (name,)
    ).fetchone()[0]
    require(previous.kb.p.digest(path) == expected, "Unverified local artifact")
    return joblib.load(path)


def finance(d):
    from importlib import import_module

    rules = import_module(
        "backend.sourcing_demo.scripts.contract_rules"
        if __package__
        else "contract_rules"
    )
    a = pd.read_sql_query("select *,sid id from financial order by day,sid", d)
    fit(
        d,
        "M5",
        a,
        "margin liquidity cash_ratio leverage utilization cash_flow previous_negative",
        "stress",
        "previous_negative",
    )
    d.execute("""create table backup as select o.incident id,d.day,max(e.delivery) maturity,p.landed,p.on_time_bp/10000.0 prior,
 count(*) lines,sum(l.qty) quantity,min(julianday(c.first_need)-julianday(l.usable)) slack,sum(l.stock)*1.0/sum(l.qty) stock_share,
 sum(l.freight)*1.0/max(1,p.landed) freight_ratio,o.status='ON_TIME' success from s6.outcomes o join s6.decisions d using(incident,plan)
 join s6.plans p on p.id=o.plan join s6.requirements c on c.incident=o.incident
 join s6.executions e on e.plan=o.plan join d8.option_allocations l on l.plan=e.plan and l.rfq=e.rfq
 where o.status!='NOT_EXECUTED' group by o.incident""")
    b = pd.read_sql_query("select * from backup order by day,id", d)
    require(len(b) == 834 and (b.day <= b.maturity).all(), "executed only")
    fit(
        d,
        "M7",
        b,
        "prior landed lines quantity slack stock_share freight_ratio",
        "success",
        "prior",
    )
    # Predict conditional duration for every order, including those that ultimately arrived on time.
    test = pd.read_sql_query(
        "select o.*,p.forecast probability from predictions p join orders o on p.id=o.id where p.model='M1' order by o.id",
        d,
    )
    model = load_model(d, "M2")
    train = orders(d)
    observed = train[
        (train.completed < "2026-01-01") & (train.duration > 0)
    ].duration.to_numpy()
    predicted = estimate(model, test[model["columns"]])
    d.execute(
        """create table exposure(id TEXT PRIMARY KEY,day,doc,probability,conditional_median,challenger_median,after_grace,mean_paise,p50,p90,p95,cvar95,assumption)"""
    )
    rng = np.random.default_rng(SEED)
    median = float(np.median(observed))
    for r, challenger in zip(test.itertuples(), predicted):
        draws = np.where(rng.random(500) < r.probability, rng.choice(observed, 500), 0)
        days = np.maximum(0, draws.astype(int) - r.grace)
        values, counts = np.unique(days, return_counts=True)
        costs = np.repeat(
            [
                min(
                    rules.money(
                        rules.charge(r.method, r.rate, int(v), r.qty, r.amount)
                    ),
                    rules.money(r.amount * r.cap_bp / 10000),
                )
                for v in values
            ],
            counts,
        )
        d.execute(
            "insert into exposure values(?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                r.id,
                r.day,
                r.doc,
                r.probability,
                median,
                float(challenger),
                float(np.mean(days > 0)),
                round(float(costs.mean())),
                int(costs[249]),
                int(costs[449]),
                int(costs[474]),
                round(float(costs[-25:].mean())),
                "Single tranche, original due, no relief, line cap only",
            ),
        )
    d.execute(
        """create table decision_exposure as select t.version,t.po,t.as_of,t.gross,t.cost,t.benefit,t.scope,e.after_grace,e.mean_paise supplier_potential_at_order from ten.reports t join exposure e on e.id=t.po join d8.recommendations r on r.version=t.version and r.unmitigated=t.gross where e.day<=t.as_of"""
    )
    require(
        not d.execute(
            "select id from exposure where p95>cvar95 or p50>p90 or after_grace not between 0 and 1"
        ).fetchone(),
        "exposure",
    )


def diagnostics(d):
    d.execute("""create temp table prior_mail as select c.sid,m.day,length(m.body) size,lower(m.body) like '%delay%' delay_word,
 lower(m.body) like '%partial%' partial_word from d8.conversations c0 join src.messages m on m.mid=c0.mid
 join d8.decision_cases c on c.incident=c0.incident where m.direction='IN'""")
    d.execute("create index mail_key on prior_mail(sid,day)")
    d.execute("""create table communication as select o.id,max(m.day) latest,count(m.day) messages,avg(m.size) mean_size,
 sum(m.delay_word) mentions,sum(m.partial_word) partials from orders o left join prior_mail m
 on m.sid=o.sid and m.day between date(o.day,'-90 days') and date(o.day,'-1 day') group by o.id""")
    d.execute("create unique index comm_key on communication(id)")
    a = orders(d).merge(
        pd.read_sql_query("select * from communication", d),
        on="id",
        validate="one_to_one",
    )
    require(not (a.latest.fillna("") >= a.day).any(), "future mail")
    fit(
        d,
        "M1_text",
        a,
        PO_COLS + " messages mean_size mentions partials",
        "late",
        "prior",
    )
    cols = "qty paise lead size_ratio lead90 transit km".split()
    tr = a.day < "2026"
    model = make_pipeline(
        SimpleImputer(strategy="median"),
        IsolationForest(n_estimators=75, random_state=SEED, max_samples=512),
    )
    model.fit(a.loc[tr, cols])
    risk = -model.decision_function(a[cols])
    cutoff = float(np.quantile(risk[tr], 0.99))
    d.execute("create table anomalies(id primary key,day,score,review,price_ratio)")
    typical = a.loc[tr].groupby("mat").paise.median()
    ratio = a.paise / a.mat.map(typical)
    d.executemany(
        "insert into anomalies values(?,?,?,?,?)",
        [
            (a.id[i], a.day[i], float(risk[i]), int(risk[i] >= cutoff), float(ratio[i]))
            for i in a.index[~tr]
        ],
    )
    save(
        d,
        "M8",
        dict(
            model=model,
            columns=cols,
            threshold=cutoff,
            name="M8",
            sklearn=sklearn.__version__,
        ),
        [
            "review",
            " ".join(cols),
            "anomaly",
            "IsolationForest",
            int(tr.sum()),
            0,
            0,
            int(((a.day >= "2026-07") & (a.day < "2027")).sum()),
            int((a.day >= "2027").sum()),
            "training 99th percentile",
            cutoff,
            "UNLABELED",
        ],
    )
    # The y labels never enter the feature transformations or the anomaly fit.
    for col in cols:
        d.execute(
            "insert into features values(?,?,?,?,NULL)",
            (
                "M8",
                col,
                int(a.loc[tr, col].isna().sum()),
                int(a.loc[tr, col].nunique()),
            ),
        )
    d.execute(
        """create view explanations as select *,row_number() over(partition by model order by importance desc,feature) rank from features where importance is not null"""
    )
    d.execute(
        """create table order_explanations(id,feature,contribution_log_odds,primary key(id,feature))"""
    )
    b = load_model(d, "M1")
    if b["algorithm"] == "logistic":
        model = b["model"]
        sample = a[(a.day >= "2026-07") & (a.due < "2027-06-30")]
        z = model[:-1].transform(sample[b["columns"]]) * model[-1].coef_[0]
        names = model[0].get_feature_names_out(b["columns"])
        for key, row in zip(sample.id, z):
            d.executemany(
                "insert into order_explanations values(?,?,?)",
                [
                    (key, str(names[i]), float(row[i]))
                    for i in np.argsort(-abs(row))[:4]
                ],
            )


def finish(d):
    from sklearn.base import clone

    a = orders(d)
    tr = a.due < "2026"
    te = (a.day >= "2026-07") & (a.due < "2027")
    b = load_model(d, "M1")
    X = a[b["columns"]]
    y = a.late

    def record(cohort, mask, p):
        d.execute(
            "insert into stress_tests values('M1',?,?,'Brier',?)",
            (cohort, int(mask.sum()), float(brier_score_loss(y[mask], p))),
        )

    record("constant", te, np.full(te.sum(), y[tr].mean()))
    for field in ["sid", "site"]:
        held = a[field].isin(sorted(a[field].unique())[::5])
        m = tr & ~held
        model = clone(b["model"]).fit(X[m], y[m])
        record("unseen " + field, te & held, model.predict_proba(X[te & held])[:, 1])
    for group, cols in [
        ("no financial", "liquidity leverage profit_margin cash_ratio"),
        ("cold", "late90 delay90 late30 lead90 size_ratio"),
    ]:
        z = X[te].copy()
        for col in cols.split():
            if col in z:
                z[col] = np.nan
        if group == "cold" and "samples" in z:
            z["samples"] = 0
        record(group, te, estimate(b, z))
    d.execute(
        """insert into stress_tests select model,split,count(*),'upper coverage',avg(actual<=upper) from predictions where upper is not null group by model,split"""
    )
    d.execute(
        """create table drift as select model,split,count(*) n,avg(actual) observed,avg(forecast) predicted,avg(forecast-actual) bias from predictions group by model,split"""
    )
    for (name,) in d.execute("select model from registry"):
        start = time.perf_counter()
        obj = load_model(d, name)
        require(obj["name"] == name, name)
        d.execute(
            "insert into stress_tests values(?,'local load',1,'ms',?)",
            (name, (time.perf_counter() - start) * 1000),
        )


def verify():
    with closing(connect(True)) as d:
        validate(d, 6)
        require(d.execute("pragma integrity_check").fetchone()[0] == "ok", "integrity")
        require(
            json.loads(d.execute("select hashes from metadata").fetchone()[0])
            == hashes(),
            "source drift",
        )
        require(
            d.execute("select count(*) from stress_tests").fetchone()[0] >= 18, "stress"
        )
        for name, h in d.execute("select model,artifact_hash from registry"):
            require(previous.kb.p.digest(ART / (name + ".joblib")) == h, name)
        REPORT.mkdir(parents=True, exist_ok=True)
        for table in [
            "scores",
            "registry",
            "audit",
            "drift",
            "stress_tests",
            "calibration",
            "pending",
            "explanations",
            "validation",
        ]:
            pd.read_sql_query("select 'SYNTHETIC' dataset,* from " + table, d).to_csv(
                REPORT / (table + ".csv"), index=False
            )
        (OUT / "validation.json").write_text(
            json.dumps(
                dict(
                    status="PASS",
                    dataset="SYNTHETIC",
                    inputs=hashes(),
                    sha256={DB: previous.kb.p.digest(OUT / DB)},
                ),
                indent=2,
            )
        )
        print("PASS phases 2-11")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    g = parser.add_mutually_exclusive_group(required=True)
    g.add_argument("--batch", type=int, choices=range(1, 7))
    g.add_argument("--verify", action="store_true")
    g.add_argument("--predict")
    args = parser.parse_args()
    if args.batch:
        stage(args.batch)
    elif args.verify:
        verify()
    else:
        with closing(connect(True)) as d:
            b = load_model(d, "M1")
            row = pd.read_sql_query(
                "select * from orders where id=? and day>=?",
                d,
                params=(args.predict, "2026-07-01"),
            )
            require(len(row) == 1, "Unknown or pre-test PO")
            print(
                "SYNTHETIC order-date delay probability",
                float(estimate(b, row[b["columns"]])[0]),
            )
