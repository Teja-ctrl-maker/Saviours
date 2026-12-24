"""Render the structured agreement, then independently read the cited pages."""

from hashlib import sha256
from itertools import islice


def sections(v):
    supplier = v["side"] == "BUY"
    rate = v["rate"]
    wording = {
        "fixed_daily": f"{rate} paise per day",
        "percentage_daily": f"{rate} basis points of delayed value per day",
        "weekly": f"{rate} basis points of delayed value per commenced week",
        "progressive": f"{rate} paise per day for days 1-2 and {rate * 3} thereafter per day",
        "per_unit": f"{rate} paise per late unit once",
        "one_time": f"{rate} paise once for late completion",
    }[v["method"]]
    yield (
        "1.1",
        "Scope",
        f"{v['name']} ({v['party']}) and {v['buyer']} incorporate the signed order schedule in INR. Orders placed {v['valid_from']} through {v['valid_to']} retain this revision until discharge. Signed order amendments prevail for their named clause only. ETA messages cannot change a deadline.",
        None,
    )
    scope = (
        f"Use the qualified site and plant schedule, minimum packs and price tiers. The agreed PO price controls. Standing discount {v['discount_bp']} bp, advance {v['advance_pct']}%, reserved capacity {v['reservation_pct']}%. Meet the site recovery target in hours."
        if supplier
        else "Use the sales order product, manufacturing plant and approved bill of materials revision. Obtain written customer approval before substitution or rescheduling."
    )
    yield (
        "1.2",
        "Commercial schedule",
        scope
        + f" Invoice payment is due in {v['payment_days']} calendar days. One basis point (bp) equals 0.01%.",
        "1.1",
    )
    partial = (
        f"First tranche at least {v['partial_min_pct']}%. Measure variable damages on each late tranche."
        if v["partial_allowed"]
        else "No split deliveries. Use full order value and quantity until completion."
    )
    yield (
        "2.1",
        "Performance",
        ("Supplier arrival" if supplier else "Buyer dispatch")
        + f" controls delivery. {partial} Confirm within 3 days of placement. Notify delay by the deadline. Replace rejects within 10 days. Review alternate sites, transfers, backups and rush costs before use.",
        "1.2",
    )
    yield (
        "2.2",
        "Delay damages",
        f"After admitted relief and {v['grace']} calendar days of grace charge {wording}. Fixed amounts follow final completion. Cap at {v['cap_bp']} bp of line value, then round half up to paise. Annual delay ceiling {v['annual_cap']} paise by assessment year. Earlier assessments consume it first, then order ID.",
        "2.1",
    )
    yield (
        "2.3",
        "Service levels",
        f"Monthly on-time in-full target {v['otif_bp']} bp and accepted quantity target 9800 bp. Require five closed assessments by adjusted due month. Exclude waivers, unresolved orders and admitted relief. Credit 20 bp of eligible turnover only when below target and no delay or quality award applies.",
        "2.1",
    )
    yield (
        "3.1",
        "Exceptional events",
        f"Only a site-linked grid outage with utility evidence, documented mitigation and notice within {v['notice_days']} days of onset qualifies. Admit attributable days up to actual delay once. Missing support requires review.",
        "2.2",
    )
    yield (
        "3.2",
        "Remedies",
        "File within 30 days of assessment. Rejects earn 50 paise each separately. Documented incremental cover, freight or warranty costs require proof and are limited to line value instead of duplicate compensation. Signed minimum-volume schedules charge 25 paise per missing unit. No implied parent guarantee.",
        "2.3",
    )


def render(db, out):
    from reportlab.pdfgen.canvas import Canvas
    from reportlab.lib.utils import simpleSplit

    folder = out / "contracts"
    folder.mkdir(exist_ok=True)
    db.execute("analyze amendments")
    for v in db.execute(
        "select * from versions join agreements using(id) order by doc"
    ):
        doc = v["doc"]
        path = folder / (doc + ".pdf")
        pdf = Canvas(str(path), pagesize=(595, 842), invariant=1)
        pdf.setTitle("Simulated agreement " + doc)
        changes = iter(
            db.execute(
                "select * from amendments join orders using(ref) where doc=? order by ref",
                (doc,),
            )
        )
        page = 0
        while True:
            rows = (
                list(sections(v))
                if not page
                else [
                    (
                        f"A.{i + 1 + 9 * (page - 1)}",
                        a["ref"],
                        f"{a['kind']} (clause {a['section']}) / {a['status']} - {a['old_value']} to {a['new_value']}. Effective if approved on {a['effective']}. Recorded {a['known']} by {a['approver'] or 'review desk'}. {a['reason']}.",
                        a["section"],
                    )
                    for i, a in enumerate(islice(changes, 9))
                ]
            )
            if not rows:
                break
            page += 1
            pdf.setFillColorRGB(0.05, 0.16, 0.26)
            pdf.rect(0, 743, 595, 99, fill=1, stroke=0)
            pdf.setFillColorRGB(0.46, 0.91, 0.83)
            pdf.setFont("Helvetica-Bold", 10)
            pdf.drawString(
                40,
                813,
                "SUPPLYGUARD    /    SIMULATED AGREEMENT    /    " + v["family"],
            )
            pdf.setFillColorRGB(1, 1, 1)
            pdf.setFont("Helvetica-Bold", 20)
            pdf.drawString(
                40,
                773,
                ("Procurement" if v["side"] == "BUY" else "Customer supply")
                if page == 1
                else "Order changes",
            )
            pdf.setFont("Helvetica", 12)
            pdf.drawRightString(555, 775, doc)
            y = 714
            for sec, title, body, ref in rows:
                known = (
                    v["known"]
                    if page == 1
                    else db.execute(
                        "select known from amendments where ref=?", (title,)
                    ).fetchone()[0]
                )
                db.execute(
                    "insert into clauses values(?,?,?,?,?,?,?,?)",
                    (doc, sec, sec.split(".")[0], page, title, body, ref, known),
                )
                pdf.setFont("Helvetica-Bold", 11)
                pdf.setFillColorRGB(0.02, 0.38, 0.38)
                pdf.drawString(40, y, sec + "    " + title)
                y -= 16
                pdf.setFont("Helvetica", 10)
                pdf.setFillColorRGB(0.1, 0.17, 0.24)
                for line in simpleSplit(body, "Helvetica", 10, 510):
                    pdf.drawString(40, y, line)
                    y -= 13
                y -= 13
            if y < 37:
                raise ValueError((doc, y))
            pdf.setFont("Helvetica", 9)
            pdf.drawString(
                40,
                26,
                "SYNTHETIC DATA   /   Offline training only   /   No legal effect",
            )
            pdf.drawRightString(555, 26, f"{doc}    /    {page}")
            pdf.showPage()
        pdf.save()
        db.execute(
            "insert into documents values(?,?,?,?)",
            (
                doc,
                "contracts/" + path.name,
                sha256(path.read_bytes()).hexdigest(),
                page,
            ),
        )


def verify_pages(db, out):
    import pymupdf

    for doc, path, digest, pages in db.execute("select * from documents"):
        file = out / path
        if sha256(file.read_bytes()).hexdigest() != digest:
            raise ValueError(path)
        with pymupdf.open(file) as pdf:
            texts = [" ".join(p.get_text().split()) for p in pdf]
            if len(texts) != pages:
                raise ValueError(doc)
            for page, sec, title, body in db.execute(
                "select page,section,title,body from clauses where doc=?", (doc,)
            ):
                if (
                    " ".join((sec + " " + title + " " + body).split())
                    not in texts[page - 1]
                ):
                    raise ValueError((doc, sec, body))
