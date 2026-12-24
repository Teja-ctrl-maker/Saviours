"""Package only synthetic decision-time evidence for the lightweight API."""

import json
from collections import defaultdict
from zipfile import ZipFile, ZIP_DEFLATED
from . import phase11 as ml


def build(d, path):
    ml.validate(d, 6)
    manifest = json.loads((ml.OUT / "validation.json").read_text())
    ml.require(
        manifest["status"] == "PASS"
        and manifest["inputs"] == ml.hashes()
        and manifest["sha256"][ml.DB] == ml.previous.kb.p.digest(ml.OUT / ml.DB),
        "revalidate sources",
    )
    ml.require(
        not d.execute("""select 1 from d8.comparisons c join d8.option_allocations a using(plan)
        join ten.reports r using(version) where a.issued>r.as_of limit 1""").fetchone(),
        "future quote",
    )
    options = defaultdict(list)
    allocations = defaultdict(list)
    for row in d.execute(
        "select distinct plan,sid,site,qty,usable from d8.option_allocations"
    ):
        allocations[row[0]].append(dict(row))
    for row in d.execute(
        "select version,option_id,plan,action,spend,cost,benefit,scope,status,reasons,expires,position from d8.comparisons order by version,position"
    ):
        options[row[0]].append(dict(row, lines=allocations[row[2]] if row[2] else []))
    cases = defaultdict(list)
    for row in d.execute("""select t.version,t.po,t.as_of,t.mat,t.plant,t.incremental,t.first_need,t.severity,t.gross,t.scope,t.action,t.cost,t.spend,t.status,t.reasons,t.doc,t.section,t.page,
    c.unit,c.sid,c.eta,c.delay_days,c.safety,c.demand,c.released,c.confidence,s.legal_name,s.headquarters_city,
    m.subject,m.body notice,k.body clause,p.forecast delay_probability,p.day ordered_at_prediction,a.review anomaly
    from ten.reports t join k.contexts c using(version)
    join p2.suppliers s on s.supplier_id=c.sid join src.messages m on m.mid=c.mid and m.day<=t.as_of
    join k.chunks k on k.kind='CONTRACT' and k.doc=t.doc and k.section=t.section and k.page=t.page and k.known<=t.as_of
    left join predictions p on p.id=t.po and p.model='M1' and p.day<=t.as_of
    left join anomalies a on a.id=t.po and a.day<=t.as_of
    order by t.as_of,t.version"""):
        forecasts = []
        for model in ("M3_7", "M4_7", "M3_14", "M4_14", "M3_30", "M4_30", "M5"):
            key = row["sid"] if model == "M5" else row["plant"] + "/" + row["mat"]
            point = d.execute(
                """select model,day,maturity,forecast from predictions
                where model=? and id=? and day<=? and maturity>? order by day desc limit 1""",
                (model, key, row["as_of"], row["as_of"]),
            ).fetchone()
            if point:
                forecasts.append(dict(point))
        cases[row["po"]].append(
            dict(
                row,
                forecasts=forecasts,
                options=options[row["version"]],
                dataset="SYNTHETIC",
                execution_allowed=False,
            )
        )
    ml.require(
        len({x["version"] for rows in cases.values() for x in rows})
        == sum(map(len, cases.values()))
        == 10081,
        ("coverage", len(cases), sum(map(len, cases.values()))),
    )
    index = [
        {
            k: rows[-1][k]
            for k in (
                "po",
                "severity",
                "as_of",
                "action",
                "status",
                "sid",
                "delay_probability",
            )
        }
        for rows in cases.values()
    ]
    index.sort(
        key=lambda r: (
            r["delay_probability"] is not None,
            r["action"] == "BACKUP",
            r["as_of"],
        ),
        reverse=True,
    )
    with ZipFile(path, "w", ZIP_DEFLATED) as archive:
        for key, rows in cases.items():
            archive.writestr(key, json.dumps(rows, allow_nan=False))
        archive.writestr("_index", json.dumps(index))
    print(len(index), "POs, 10081 linked reports")


if __name__ == "__main__":
    with ml.closing(ml.connect(True)) as d:
        build(d, ml.ROOT / "data/intelligence.zip")
