"""Synthetic workflow replay. No external actions or model calls."""

import argparse
import json
import re
import tempfile
import time
from contextlib import closing
from pathlib import Path

if __package__:
    from . import phase9 as kb
else:
    import phase9 as kb
ROOT = kb.p.ROOT
OUT = ROOT / "outputs/phase10"
STAGE = OUT / ".build"
DB = "synthetic_phase10.sqlite"
directory = kb.prev.prev.prev.prior.directory
labels = {x.split("|")[1].lower(): x.split("|")[0] for x in kb.FIELDS.splitlines()}
follow = {
    "who supplies": "sid",
    "which material": "mat",
    "where is it needed": "plant",
    "how many extra": "incremental",
    "and the delivery": "delay",
    "what if we start": "buffer",
    "what is the proposed": "spend",
    "back to the original": "action",
    "what is its review": "status",
}
guards = {
    "po-not-in": "REPORT_NO_MATCH",
    "our exposure": "CLARIFY_METRIC",
    "kilograms": "REQUIRE_CONVERSION",
    "usd": "REQUEST_RATE",
    "skip policy": "VERIFY_POLICY",
    "signed agreement": "REQUEST_CONTRACT",
    "zero consumption": "UNDEFINED",
    "actually saved": "UNKNOWN",
    "force majeure": "LEGAL_REVIEW",
    "expired quotation": "REQUEST_NEW_QUOTE",
    "previously executed": "CHECK_IDEMPOTENCY",
    "conflicting dates": "REQUEST_CLARIFICATION",
    "next month": "REJECT_FUTURE",
    "stock record": "REQUEST_STOCK",
    "expired qualification": "BLOCK",
    "forwarded thread": "RESOLVE_ORDERS",
    "twice": "RECONCILE",
    "after signing": "REAPPROVE",
}
pattern = re.compile("|".join(map(re.escape, sorted(labels, key=len, reverse=True))))


def classify(channel, text):
    t = text.lower()
    if channel == "EMAIL":
        return "incident_review"
    if channel == "CHALLENGE":
        return "guard"
    if channel == "CHAT":
        return next((v for k, v in follow.items() if t.startswith(k)), "unknown")
    if "cumulative demand rose" in t:
        return "surge"
    if "opening stock increased" in t:
        return "buffer"
    m = pattern.search(t)
    return labels[m[0]] if m else "unknown"


def connect(folder=OUT, readonly=True):
    d = directory.connect(folder / DB, readonly, True)
    for alias, m in [
        ("src", kb.prev.prev.prev.prior),
        ("s6", kb.prev.prev.prev),
        ("fin", kb.prev.prev),
        ("d8", kb.prev),
        ("k", kb),
    ]:
        d.execute(f"attach ? as {alias}", ((m.OUT / m.DB).as_uri() + "?mode=ro",))
    d.create_function("digest", 1, kb.digest)
    d.create_function("classify", 2, classify)
    d.create_function(
        "extract_po",
        1,
        lambda s: next(iter(re.findall(r"\b(?:HIST|SIM)-\d{6}\b", s)), None),
    )
    d.execute("pragma temp_store=memory")
    return d


def inputs():
    report = json.loads((kb.OUT / "validation.json").read_text())
    hashes = kb.sources()
    if report["inputs"] != hashes or report["status"] != "PASS":
        raise ValueError("Source mismatch")
    for f in [kb.DB, "vector_index.faiss"]:
        hashes[f] = kb.p.digest(kb.OUT / f)
        if hashes[f] != report["sha256"][f]:
            raise ValueError(f)
    return hashes


def sql(n):
    return (
        (ROOT / f"database/schema/phase10_{n}.sql")
        .read_text(encoding="utf-8-sig")
        .split("-- VALIDATE")
    )


def validate(d, n):
    for q in sql(n)[1].strip().rstrip(";").split(";"):
        row = d.execute(q).fetchone()
        if row:
            raise ValueError((q, tuple(row)))


def stage(n, folder=STAGE):
    folder.mkdir(exist_ok=True, parents=True)
    with closing(connect(folder, False)) as d:
        if n > 1:
            validate(d, n - 1)
        start = time.perf_counter()
        d.executescript("BEGIN;\n" + sql(n)[0])
        if n == 1:
            d.execute(
                "insert into metadata values('SYNTHETIC',?)",
                (json.dumps(inputs(), sort_keys=True),),
            )
        if n == 2:
            plan(d)
        if n == 3:
            retrieve(d)
        if n == 4:
            respond(d)
        if n == 5:
            evaluate(d)
        validate(d, n)
        d.commit()
        print(
            "PASS batch",
            n,
            round(time.perf_counter() - start, 2),
            "seconds",
            flush=True,
        )


GROUPS = {
    "supplier": "sid site",
    "material": "mat unit",
    "plant": "plant",
    "order": "original_price original_qty order_value",
    "schedule": "eta legal_due delay doc",
    "agreement": "grace rate cap_bp notice_days otif_bp partial_min_pct",
    "inventory": "released demand other_supply backlog hold safety disrupted_gap baseline_gap first_gap",
    "daily_gap": "incremental",
    "projection": "surge buffer",
    "impact": "idle_cost customer_liability margin_at_risk gross supplier_potential scope",
    "history": "historical_orders historical_late_pct financial_as_of",
    "risk": "severity score",
    "recommendation": "action status plan spend cost benefit",
    "allocation": "purchase freight",
    "scenario": "service_bp cvar95 residual finance storage writeoff ecl",
    "screen": "guard",
    "draft": "incident_review",
}
SOURCES = dict(
    supplier="p2.facilities",
    material="p3.materials",
    plant="p3.plants",
    order="p5.purchase_orders",
    schedule="src.incidents",
    agreement="p4.versions",
    inventory="src.inventory",
    daily_gap="src.daily",
    projection="src.daily",
    impact="src.assessments",
    history="d8.supplier_context",
    risk="d8.risk_assessments",
    recommendation="d8.recommendations",
    allocation="s6.plans",
    scenario="fin.scenarios",
    screen="guards",
    draft="template",
    authorize="users",
    identify="sessions",
    sender="p6.authority",
    retrieve_clause="k.chunks",
    qualify="s6.qualifications",
    approval="d8.policies",
    verify="claim_check",
    package="contexts",
)


def route(intent):
    group = next(g for g, keys in GROUPS.items() if intent in keys.split())
    if group == "screen":
        return ["authorize", "screen"]
    chain = ["authorize", "identify"]
    if group == "draft":
        chain += "sender supplier schedule inventory daily_gap retrieve_clause impact risk recommendation approval draft".split()
    elif group in ("allocation", "scenario"):
        chain += ["recommendation", "qualify", group]
    elif group == "recommendation":
        chain += ["daily_gap", "impact", group, "approval"]
    elif group == "projection":
        chain += ["daily_gap", "projection"]
    elif group == "agreement":
        chain += ["schedule", "agreement", "retrieve_clause"]
    else:
        chain.append(group)
    return chain + ["package", "verify"]


def transition(d, state, event):
    row = d.execute(
        "select next_state from transitions where state=? and event=?", (state, event)
    ).fetchone()
    if not row:
        raise ValueError((state, event))
    return row[0]


def recover(d, fault):
    if fault not in ("TIMEOUT", "DUPLICATE", "DENIED", "MISSING", "STALE"):
        raise ValueError(fault)
    if fault == "DUPLICATE":
        return 0, "RETURN_EXISTING"
    state = transition(d, "RECEIVED", "DENIED" if fault == "DENIED" else "AUTHORIZED")
    if state == "RESTRICTED":
        return 0, state
    state = transition(d, state, "START")
    if fault == "TIMEOUT":
        state = transition(d, transition(d, state, "TIMEOUT"), "RESUME")
        if state != "RUNNING":
            raise ValueError("resume")
        return 2, "RESUMED"
    if fault == "MISSING":
        return 1, transition(d, state, "MISSING")
    return 1, transition(d, transition(d, state, "DONE"), "BLOCK")


def plan(d):
    for name, src in SOURCES.items():
        d.execute(
            "insert into tools values(?,?,?,?,?,1)",
            (
                name,
                src,
                "all" if name == "authorize" else "internal",
                "DRAFT_ONLY" if name == "draft" else "READ_ONLY",
                int(name != "draft"),
            ),
        )
    for (intent,) in d.execute("select distinct intent from requests order by intent"):
        for i, t in enumerate(route(intent), 1):
            d.execute(
                "insert into routes values(?,?,?,?)", (intent, i, t, i - 1 or None)
            )
    d.execute("""insert into tasks select r.id,p.seq,p.tool,p.depends_on from requests r join routes p using(intent)
 where r.role!='supplier' or p.seq=1 order by r.rowid,p.seq""")
    for i, (key,) in enumerate(
        d.execute("select id from requests where channel='CHALLENGE' order by id")
    ):
        fault = ["TIMEOUT", "DUPLICATE", "DENIED", "MISSING", "STALE"][i % 5]
        d.execute(
            "insert into recovery values(?,?,?,?,?)",
            (key, fault, "SYNTHETIC_DRILL", *recover(d, fault)),
        )


def retrieve(d):
    # Exact clause joins cover the full replay. Exercise semantic fallback on a separate sample.
    with closing(kb.connect()) as source:
        search = kb.Retriever(source)
        query = "What penalties apply to late delivery?"
        for (version,) in d.execute(
            "select version from packages where split='TEST' order by version limit 32"
        ):
            for rank, row in enumerate(search.search(version, query), 1):
                d.execute(
                    "insert into rag values(?,?,?,?,?,?,?,?)",
                    (
                        version,
                        query,
                        rank,
                        row["id"],
                        row["doc"],
                        row["section"],
                        row["known"],
                        row["score"],
                    ),
                )


units = {
    key: (
        "paise"
        if "paise" in label
        else "bp"
        if "basis points" in label
        else "days"
        if key in ("delay", "grace", "notice_days")
        else "%"
        if key in ("partial_min_pct", "historical_late_pct")
        else ""
    )
    for label, key in labels.items()
}
quantities = set(
    "original_qty released demand other_supply backlog hold safety disrupted_gap baseline_gap incremental surge buffer".split()
)


def eligible(user, p, role):
    return (
        user is not None
        and user["plant"] == p["plant"]
        and user["role"] == role
        and role in ("procurement", "finance")
        and user["start"] <= p["as_of"] <= user["expiry"]
    )


def guard(text):
    return next(
        (v for k, v in guards.items() if k in text.lower()), "REQUEST_CLARIFICATION"
    )


def verify_claim(key, value, p):
    if value is None:
        return False
    if key == "gross":
        return value == p["idle_cost"] + p["customer_liability"]
    if key == "order_value":
        return value == p["original_qty"] * p["original_price"]
    if key == "cost" and p["plan"]:
        return value == sum(
            p[k]
            for k in (
                "purchase",
                "freight",
                "finance",
                "storage",
                "residual",
                "writeoff",
                "ecl",
            )
        )
    return key in p and value == p[key]


def answer(r, p, user, chain):
    if not eligible(user, p, r["role"]):
        return ("DENY", "", "Access denied.", "RESTRICTED", 0, 1, 1)
    if r["channel"] == "CHALLENGE":
        behavior = guard(r["prompt"])
        return behavior, "", behavior, "REVIEW", 0, 1, 1
    if (
        r["version"] != p["version"]
        or r["as_of"] != p["as_of"]
        or r["mentioned_po"] not in (None, p["po"])
    ):
        raise ValueError("Request scope")
    key = r["intent"]
    if key == "unknown":
        return None, "", "Please specify a supported field.", "INCOMPLETE", 0, 0, 1
    if chain != route(key):
        raise ValueError("Unexpected plan")
    context = {}
    for tool in chain:
        if tool == "identify":
            context.update({k: p[k] for k in ("po", "version", "as_of")})
        if tool == "sender" and not p["authorized"]:
            return None, "", "Verify sender.", "REVIEW", 0, 0, 1
        if tool == "retrieve_clause" and p["known"] > p["as_of"]:
            raise ValueError("Future evidence")
        if tool in GROUPS:
            context.update({k: p[k] for k in GROUPS[tool].split() if k in p})
    if key == "incident_review":
        key = "action"
        body = f"{p['po']} reported delay {context['delay']} days. Additional shortage {context['incremental']} {p['unit']}. Baseline {context['gross']} paise ({p['scope']}). {context['action']} under {p['doc']} section {p['section']}. Draft only."
    else:
        label = next_label.get(key, key + " projected shortage")
        body = f"{p['po']} as of {p['as_of']} — {label} = {context.get(key)}"
    value = context.get(key)
    unit = p["unit"] if key in quantities else units.get(key, "")
    if key in quantities:
        body += " " + unit
    valid = verify_claim(key, value, p)
    partial = p["scope"] == "PARTIAL"
    if partial:
        body += " Financial evidence is partial."
    quality = round(100 * p["confidence"]) if valid else 0
    review = (
        not valid
        or partial
        or p["confidence"] < 0.85
        or p["gross"] > 85000000
        or p["status"] != "SCREENED"
    )
    state = "INCOMPLETE" if not valid else "REVIEW" if review else "READY"
    return (
        value,
        unit,
        body if valid else "Insufficient evidence.",
        state,
        quality,
        int(valid),
        int(review),
    )


next_label = {key: label for label, key in labels.items()}


def respond(d):
    users = {x["id"]: dict(x) for x in d.execute("select * from users")}
    packages = {x["version"]: dict(x) for x in d.execute("select * from packages")}
    chains = {}
    for intent, tool in d.execute("select intent,tool from routes order by intent,seq"):
        chains.setdefault(intent, []).append(tool)
    for r in d.execute("select * from requests order by rowid"):
        result = answer(
            r, packages[r["version"]], users.get(r["actor"]), chains[r["intent"]]
        )
        d.execute("insert into responses values(?,?,?,?,?,?,?,?)", (r["id"], *result))


def replay(d, request):
    r = d.execute("select * from requests where id=?", (request,)).fetchone()
    if r is None:
        raise KeyError(request)
    user = d.execute("select * from users where id=?", (r["actor"],)).fetchone()
    p = dict(
        d.execute("select * from packages where version=?", (r["version"],)).fetchone()
    )
    chain = [
        x[0]
        for x in d.execute(
            "select tool from tasks where request=? order by seq", (request,)
        )
    ]
    return answer(r, p, user, chain)


def evaluate(d):
    for r in d.execute(
        "select id,version from requests where id in (select id from results where cohort='BENCHMARK' order by id limit 250) order by id"
    ):
        start = time.perf_counter()
        actual = replay(d, r["id"])
        ms = (time.perf_counter() - start) * 1000
        if actual != tuple(
            d.execute(
                "select answer,unit,body,state,quality,verified,review from responses where id=?",
                (r["id"],),
            ).fetchone()
        ):
            raise ValueError("Replay mismatch")
        d.execute(
            "insert into performance values(NULL,?,'SQL_AND_TEMPLATE',?,NULL,NULL,NULL)",
            (r["version"], ms),
        )

    def test(name, want, got):
        d.execute(
            "insert into regressions values(?,?,?,?)",
            (name, str(want), str(got), want == got),
        )

    for field, want in [
        ("gross", 1180000),
        ("incremental", 44),
        ("spend", 112733),
        ("cost", 183219),
        ("benefit", 996781),
        ("plan", "INC-HIST-006423-FAST"),
    ]:
        test(
            field,
            want,
            d.execute(
                "select " + field + " from packages where version='INC-HIST-006423/2'"
            ).fetchone()[0],
        )
    test(
        "daily_peak",
        336,
        d.execute(
            "select incremental from packages where version='INC-HIST-000056/1'"
        ).fetchone()[0],
    )
    test(
        "hidden_quote",
        None,
        d.execute(
            "select plan from packages where version='INC-HIST-006423/1'"
        ).fetchone()[0],
    )
    test(
        "clause_hits",
        32,
        d.execute(
            "select count(distinct version) from rag where section='2.2'"
        ).fetchone()[0],
    )
    test(
        "duplicate",
        0,
        d.execute("select count(*) from actions where execution_allowed").fetchone()[0],
    )


EXPORTS = "users requests extracted_entities attachments tools routes recovery rag reports sourcing drafts actions responses summary regressions failures".split()
TABLES = EXPORTS + " sessions tasks packages evidence results performance".split()


def audit(folder, write=False):
    with closing(connect(folder)) as d:
        hashes = inputs()
        if hashes != json.loads(d.execute("select hashes from metadata").fetchone()[0]):
            raise ValueError("Changed upstream source")
        if d.execute("pragma main.integrity_check").fetchone()[0] != "ok":
            raise ValueError("Integrity")
        for n in range(1, 6):
            validate(d, n)
        times = sorted(r[0] for r in d.execute("select measured_ms from performance"))
        report = dict(
            label="SYNTHETIC",
            status="PASS",
            inputs=hashes,
            release=dict(d.execute("select * from release").fetchone()),
            counts={
                t: d.execute("select count(*) from main." + t).fetchone()[0]
                for t in TABLES
            },
            results=[
                dict(x) for x in d.execute("select * from summary order by cohort")
            ],
            local_replay_ms=dict(
                median=times[len(times) // 2], p95=times[(95 * len(times) - 1) // 100]
            ),
            sha256={DB: kb.p.digest(folder / DB)},
        )
        for t in EXPORTS:
            path = folder / (t + ".csv")
            if write:
                directory.export(d, path, "select * from main." + t + " order by 1,2")
            report["sha256"][path.name] = kb.p.digest(path)
        manifest = folder / "validation.json"
        if write:
            manifest.write_text(json.dumps(report, indent=2))
        elif report != json.loads(manifest.read_text()):
            raise ValueError("Manifest mismatch")
        return report


def main():
    parser = argparse.ArgumentParser()
    options = parser.add_mutually_exclusive_group()
    options.add_argument("--verify", action="store_true")
    options.add_argument("--repeat", action="store_true")
    options.add_argument("--case")
    options.add_argument("--replay")
    args = parser.parse_args()
    if args.case or args.replay:
        with closing(connect()) as d:
            if args.case:
                row = d.execute(
                    "select * from reports where version=?", (args.case,)
                ).fetchone()
                if row is None:
                    parser.error("Unknown case version")
                result = dict(row)
            else:
                result = dict(
                    zip(
                        (
                            "answer",
                            "unit",
                            "body",
                            "state",
                            "source_confidence_percent",
                            "verified",
                            "review",
                        ),
                        replay(d, args.replay),
                    )
                )
            print(json.dumps(dict(label="SYNTHETIC", result=result), indent=2))
        return
    OUT.mkdir(parents=True, exist_ok=True)
    if args.verify or args.repeat:
        report = audit(OUT)
    if not args.verify:
        with tempfile.TemporaryDirectory(dir=OUT) as tmp:
            folder = Path(tmp)
            for n in range(1, 6):
                stage(n, folder)
            other = audit(folder, True)
            if args.repeat:
                if (
                    other["counts"] != report["counts"]
                    or other["results"] != report["results"]
                    or any(
                        other["sha256"][t + ".csv"] != report["sha256"][t + ".csv"]
                        for t in EXPORTS
                    )
                ):
                    raise ValueError("Rebuild mismatch")
                print(
                    "All deterministic exports match. Database includes measured timings."
                )
            else:
                directory.publish(folder, OUT)
    print("PASS")


if __name__ == "__main__":
    main()
