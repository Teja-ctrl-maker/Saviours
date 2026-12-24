"""Local synthetic review outputs. No mail client or delivery queue."""

from contextlib import closing
from datetime import datetime, timezone
from backend.sourcing_demo.scripts import phase10


def evidence(a):
    """Match the dated allocation before attributing a modeled net benefit."""
    q = a["quote_review"]
    if not (phase10.OUT / phase10.DB).is_file():
        return None, None
    with closing(phase10.connect()) as db:
        source = db.execute(
            "select sender,mat,authorized from packages where po=? and as_of=? order by version limit 1",
            (a["po"], a["as_of"]),
        ).fetchone()
        sender = (
            source["sender"]
            if source and source["authorized"] and source["sender"].endswith(".example")
            else None
        )
        if not q["allocations"]:
            return sender, None
        fields = ("rfq", "sid", "site", "price", "freight", "usable")
        actual = sorted(
            tuple(x[k] for k in fields) + (x["units"],) for x in q["allocations"]
        )
        for row in db.execute(
            """select * from packages where po=? and as_of=? and eta=? and legal_due=? and incremental=? and first_need=? and gross=? and spend=? and scope='MODELED' and plan is not null and cost is not null and benefit is not null""",
            (
                a["po"],
                q["as_of"],
                a["eta"],
                a["due"],
                a["incremental"],
                a["first_need"],
                a["gross_paise"],
                q["spend_paise"],
            ),
        ):
            expected = sorted(
                tuple(x[k] for k in fields) + (x["qty"],)
                for x in db.execute(
                    "select * from d8.option_allocations where plan=?", (row["plan"],)
                )
            )
            extra = {
                k: row[k] for k in ("residual", "finance", "storage", "writeoff", "ecl")
            }
            if (
                expected == actual
                and None not in extra.values()
                and row["spend"] + sum(extra.values()) == row["cost"]
                and row["gross"] - row["cost"] == row["benefit"]
            ):
                return sender, dict(
                    option=row["option_id"],
                    cost_paise=row["cost"],
                    savings_paise=row["benefit"],
                    components_paise=extra,
                )
        return sender, None


def finalize(report, *, historical=False):
    """Populate once, after the approval check and before the SQLite commit."""
    a = report.get("assessment")
    if (
        not (
            report.get("dataset") == "SYNTHETIC"
            and report.get("execution_allowed") is False
            and report.get("status") == "COMPLETED"
            and report.get("review", {}).get("approved")
            and a
            and a.get("quote_review")
        )
        or "final_mitigation" in report
    ):
        return False
    q = a["quote_review"]
    lines = q["allocations"]
    if sum(x["units"] * x["price"] + x["freight"] for x in lines) != q["spend_paise"]:
        raise ValueError("Supplier spend does not reconcile")
    recipient, model = evidence(a)
    po = a["po"]
    if a["incremental"] and a["first_need"]:
        ask = (
            f"Please confirm how much of the {a['incremental']} {a['unit']} needed by {a['first_need']} "
            "you can deliver by that date. If you can deliver only part of this quantity, "
            "please give the quantity and arrival date for the balance."
        )
    else:
        ask = "Please confirm the quantity and delivery schedule."
    body = (
        f"Hello,\n\nThank you for the update on {po}. We have reviewed the proposed arrival date of {a['eta']}. "
        f"Our agreed deadline remains {a['due']}.\n\n{ask} Please share the dispatch reference when available."
        "\n\nAny schedule change requires separate approval.\n\nProcurement team"
    )
    report["final_mitigation"] = dict(
        generated_at=datetime.now(timezone.utc).isoformat(),
        generated_for="existing_approval" if historical else "approval",
        action="BACKUP" if lines else "MONITOR",
        model=model,
        email=dict(
            status="DRAFT_ONLY",
            recipient=recipient,
            subject=f"Re: {po} | Delivery confirmation",
            body=body,
        ),
    )
    return True
