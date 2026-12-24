"""Synthetic incident analysis and review. No live supplier or model credentials."""

import json
from contextlib import closing
from datetime import date
from decimal import Decimal
from hashlib import sha256
from uuid import uuid4
from functools import lru_cache
from zipfile import ZipFile
from fastapi import APIRouter, HTTPException, Query, Path as PathParam
from fastapi.responses import FileResponse
from backend import PROJECT_ROOT

router = APIRouter()
ARCHIVE = PROJECT_ROOT / "data/intelligence.zip"


@lru_cache(maxsize=1)
def archive():
    return ZipFile(ARCHIVE)


@lru_cache(maxsize=1)
def index():
    return json.loads(archive().read("_index"))


@router.get("/intelligence")
def page():
    return FileResponse(PROJECT_ROOT / "frontend/railway/intelligence.html")


@router.get("/api/intelligence")
def search(q: str = Query("", max_length=60), offset: int = Query(0, ge=0)):
    term = q.strip().upper()
    rows = [
        r
        for r in index()
        if any(term in r[k] for k in ("po", "sid", "severity", "status", "action"))
    ]
    return dict(dataset="SYNTHETIC", total=len(rows), items=rows[offset : offset + 50])


@router.get("/api/intelligence/{po}")
def replay(
    po: str = PathParam(pattern=r"^(HIST|SIM)-[0-9]{6}$"),
    revision: int | None = Query(None, ge=1),
    question: str = Query("", max_length=240),
):
    try:
        rows = json.loads(archive().read(po))
    except KeyError:
        raise HTTPException(404, "Unknown synthetic PO")
    if revision and revision > len(rows):
        raise HTTPException(404, "Unknown revision")
    r = rows[(revision or len(rows)) - 1]
    r.update(revision=revision or len(rows), revisions=len(rows))
    r["draft"] = (
        f"Please confirm the revised arrival of {r['mat']} for {po} on {r['eta']} and advise whether partial delivery is possible before {r['first_need']}. Please provide supporting documentation. No changes are authorized."
    )
    r["citation"] = f"{r['doc']} §{r['section']} p. {r['page']}"
    q = question.lower()
    if any(x in q for x in ("contract", "grace", "penalty")):
        answer = r["clause"] + " • " + r["citation"]
    elif any(x in q for x in ("shortage", "quantity", "gap")):
        answer = (
            f"Additional shortage of {r['incremental']} {r['unit']} • {r['version']}"
        )
    elif any(x in q for x in ("cost", "spend", "budget", "price")):

        def amount(value):
            return "unknown" if value is None else f"INR {value / 100:,.2f}"

        answer = (
            f"Proposed spend {amount(r['spend'])} • Modeled cost {amount(r['cost'])} "
            f"• {r['scope']} • {r['version']}. Do not add these amounts."
        )
    elif any(x in q for x in ("risk", "exposure")):
        answer = (
            f"Gross {r['scope']} exposure INR {r['gross'] / 100:,.2f} • {r['version']}"
            if r["gross"] is not None
            else "Unknown exposure"
        )
    elif "supplier" in q:
        answer = f"{r['legal_name']} • {r['sid']}"
    else:
        answer = "No supported answer. Ask about shortage, cost, exposure, supplier or contract."
    return dict(r, answer=answer)


@router.post("/api/intelligence/{po}/screen")
def screen(
    po: str = PathParam(pattern=r"^(HIST|SIM)-[0-9]{6}$"),
    arrival: date = Query(...),
    compare_quotes: bool = False,
):
    """Recalculate at initial intake. Never reuse a later sourcing or approval decision."""
    from backend.sourcing_demo.scripts import incident_pipeline as pipeline

    if not (pipeline.OUT / pipeline.DB).is_file():
        raise HTTPException(
            503, "Build the local incident dataset to run calculations."
        )
    original = replay(po, revision=1, question="")
    eta = arrival.isoformat()
    with closing(pipeline.connect()) as db:
        if not db.execute(
            "select 1 from p5.impacts where po=? and affected>0", (po,)
        ).fetchone():
            raise HTTPException(404, "Missing order impact.")
        # Shadow output tables only in this connection. All attached sources open read-only.
        for table in ("daily", "inventory", "customer_impact"):
            db.execute(
                f"create temp table {table} as select * from main.{table} where 0"
            )
        risk = pipeline.risk
        planner = risk.Planner(db, inventory_po=po)
        order = dict(planner.orders[po])
        if any(
            original[key] != order[key]
            for key in ("as_of", "mat", "plant", "sid", "doc")
        ):
            raise HTTPException(409, "Archive and local order versions disagree.")
        if eta < max(order["as_of"], order["due"]) or eta >= risk.sim.END:
            raise HTTPException(
                422,
                "Use an arrival on or after intake and original due date, before 2027-06-30.",
            )
        order["projected_eta"] = eta
        order["projected_release"] = risk.sim.shift(eta, 1)
        peak, first, idle, liability, margin, truncated, unassigned = planner.inventory(
            order, po
        )
        terms = planner.terms[order["doc"]]
        _, waived = risk.rules.resolve(
            order["due"], planner.changes.get(po), order["as_of"], order["as_of"]
        )
        _, _, _, potential = risk.rules.damages(
            terms,
            order["qty"],
            order["paise"],
            order["legal_due"],
            [(eta, order["qty"])],
            0,
            terms["partial_allowed"],
        )
        quotes = None
        if compare_quotes:
            from backend.app.quote_review import compare

            latest = replay(po, revision=None, question="")
            quotes = compare(db, order, latest["as_of"])
        partial = bool(truncated or unassigned)
        request = (
            f" Can you expedite {peak} {order['unit']} by {first}?" if peak else ""
        )
        result = dict(
            dataset="SYNTHETIC",
            po=po,
            as_of=order["as_of"],
            eta=eta,
            due=order["legal_due"],
            delay_days=max(0, risk.sim.gap(eta, order["legal_due"])),
            incremental=peak,
            unit=order["unit"],
            first_need=first,
            scope="PARTIAL" if partial else "MODELED",
            quote_review=quotes,
            idle_paise=idle,
            customer_liability_paise=liability,
            gross_paise=idle + liability,
            potential_supplier_charge_paise=0 if waived else potential,
            citation=original["citation"],
            action="REQUEST_QUOTES" if peak else "MONITOR",
            status="REVIEW",
            execution_allowed=False,
            draft=f"Please confirm arrival of {order['mat']} for {po} on {eta}.{request} Please provide dispatch evidence. No schedule change is approved.",
        )
        return dict(result, preview_hash=fingerprint(result))


def fingerprint(report):
    return sha256(
        json.dumps(report, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


@router.post("/api/intelligence/{po}/review")
def save_review(
    po: str = PathParam(pattern=r"^(HIST|SIM)-[0-9]{6}$"),
    arrival: date = Query(...),
    preview: str = Query(..., pattern=r"^[a-f0-9]{64}$"),
):
    """Save exactly the recalculated synthetic preview for a separate review."""
    from backend.app.db import save_submission

    result = screen(po, arrival, True)
    if preview != result["preview_hash"]:
        raise HTTPException(409, "Calculation changed. Recalculate before saving.")
    quotes = result["quote_review"]
    reasons = ["SYNTHETIC_REVIEW_ONLY"]
    if result["scope"] != "MODELED" or quotes["status"] not in {
        "REVIEW",
        "NO_SHORTAGE",
    }:
        reasons.append("INCOMPLETE_FINANCIAL_EVIDENCE")

    def inr(paise):
        return None if paise is None else format(Decimal(paise) / 100, ".2f")

    submitted = dict(
        po_id=po,
        as_of_ist=result["as_of"],
        arrival_day=result["eta"],
        source_name="SYNTHETIC_SCREEN",
        notice_text="Synthetic ETA scenario",
        preview_hash=preview,
    )
    report = dict(
        incident_id=str(uuid4()),
        status="PAUSED_HITL_REQUIRED",
        dataset="SYNTHETIC",
        execution_allowed=False,
        affected_pos=[po],
        purchase_order=dict(
            po_id=po, delivery_deadline=result["due"], unit=result["unit"]
        ),
        financial_breakdown=dict(
            currency="INR",
            backup_cost=inr(quotes.get("spend_paise")),
            total_exposure=inr(result["gross_paise"]),
            exposure_is_lower_bound=result["scope"] != "MODELED",
            basis="Gross before mitigation. Proposed spend is separate.",
        ),
        summary="Simulated assessment only. Approval does not place an order or send email.",
        review=dict(required=True, approved=False, reasons=reasons),
        assessment=result,
    )
    return save_submission(
        "synthetic-screen-" + preview,
        submitted,
        {"po_linked": True, "synthetic": True},
        report,
        linked=True,
    )
