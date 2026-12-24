"""Offline conversations, evidence CSV payloads and extractive labels."""

from collections import defaultdict
from hashlib import sha256
import csv
import io

if __package__:
    from . import disruption_events as sim
else:
    import disruption_events as sim


def digest(text):
    return sha256(text.encode()).hexdigest()


def generate(db):
    contacts = {r["id"]: r for r in db.execute("select * from p6.contacts")}
    orders = {
        r["po"]: r
        for r in db.execute("""select p.*,i.as_of,i.latest_promise,i.projected_eta,i.evidence,i.scenario,i.legal_due,o.thread_id,o.cause
 from p5.purchase_orders p join p5.impacts i using(po) left join p2.orders o on po=order_id""")
    }
    db.executemany(
        "insert into threads values(?,?,?)",
        [
            (o["thread_id"] or "TEST-" + po, po, o["sid"])
            for po, o in sorted(orders.items())
        ],
    )
    changes = {x["ref"]: x for x in db.execute("select * from p4.amendments")}
    previous = {}
    count = defaultdict(int)
    initial = {}

    def fact(mid, did, text, field, value, assertion, day):
        q = str(value)
        start = text.rindex(q) if did else text.index(q)
        return db.execute(
            "insert into facts values(null,?,?,?,?,?,?,?,?,?)",
            (mid, did, field, q, assertion, day, q, start, start + len(q)),
        ).lastrowid

    def attach(mid, po, kind, issuer, day, fields, verify="SYNTHETIC_SOURCE"):
        did = f"{mid}-{kind}"
        f = io.StringIO()
        w = csv.writer(f)
        w.writerow(["label", "po", "issuer", "date", *fields])
        w.writerow(["SYNTHETIC", po, issuer, day, *fields.values()])
        text = f.getvalue()
        db.execute(
            "insert into documents values(?,?,?,?,?,?,?,?,?,?,?)",
            (
                did,
                mid,
                kind,
                issuer,
                day,
                day,
                po,
                did + ".csv",
                digest(text),
                text,
                verify,
            ),
        )
        for k, v in fields.items():
            fact(mid, did, text, k, v, verify, day)
        return did

    def send(po, day, kind, direction, content, source=None, role=None):
        o = orders[po]
        thread = o["thread_id"] or "TEST-" + po
        role = role or {
            "QUALITY": "QUALITY",
            "NEGOTIATE": "ACCOUNT",
            "OFFER": "ACCOUNT",
            "ESCALATION": "ACCOUNT",
            "DELAY": "SITE",
        }.get(kind, "LOGISTICS")
        cid = o["site"] + "/SITE" if role == "SITE" else o["sid"] + "/" + role
        person = contacts[cid]
        buyer = "planning@buyer.example"
        incoming = direction == "IN"
        sender, recipient = (
            (person["email"], buyer) if incoming else (buyer, person["email"])
        )
        title = kind.replace("_", " ").title()
        name = person["name"]
        hello = ["Hello", "Good morning", "Dear colleagues", "Hi team"][
            sim.draw(thread + kind, 4)
        ]
        body = (
            f"{hello},\n\n{content}\n\nRegards,\n"
            + (name if incoming else "Buyer planning")
            + "\n[SYNTHETIC]"
        )
        count[thread] += 1
        subject = ("Re: " if count[thread] > 1 else "") + po + " | " + title
        authority = {
            "CONFIRM": "ETA",
            "DELAY": "ETA",
            "OFFER": "PRICE",
            "QUALITY_REPLY": "QUALITY",
            "WAIVER_REQUEST": "EXTENSION",
            "FM_REQUEST": "FM",
            "EXTENSION_REQUEST": "EXTENSION",
            "SCHEDULE": "ETA",
        }.get(kind)
        certainty = {
            "DELAY": "REVISED",
            "CONFIRM": "FIRM",
            "SCHEDULE": "TENTATIVE",
            "STRESS_ALERT": "SCENARIO",
            "FM_REQUEST": "REQUEST",
            "WAIVER_REQUEST": "REQUEST",
            "EXTENSION_REQUEST": "REQUEST",
        }.get(kind, "INFORMATION")
        mid = db.execute(
            "insert into messages values(null,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                thread,
                previous.get(thread),
                count[thread],
                day,
                sender,
                recipient,
                cid,
                direction,
                kind,
                subject,
                body,
                digest(body),
                source,
                authority,
                certainty,
                int(
                    kind
                    in [
                        "DELAY",
                        "FM_REQUEST",
                        "REQUEST",
                        "QUALITY",
                        "EXTENSION_REQUEST",
                    ]
                ),
            ),
        ).lastrowid
        previous[thread] = mid
        fact(mid, None, body, "po", po, "REFERENCE", day)
        if kind == "DELAY":
            fact(
                mid,
                None,
                body,
                "cause",
                o["cause"].lower().replace("_", " "),
                "REPORTED",
                day,
            )
        if o["mat"] in body:
            fact(mid, None, body, "material", o["mat"], "REFERENCE", day)
        if kind in ("CONFIRM", "DELAY", "STRESS_ALERT", "REQUEST"):
            fact(
                mid,
                None,
                body,
                "quantity",
                str(o["qty"]) + " " + o["unit"],
                certainty,
                day,
            )
            value = (
                o["projected_eta"] if kind in ("DELAY", "STRESS_ALERT") else o["due"]
            )
            fid = fact(
                mid,
                None,
                body,
                "eta" if kind != "REQUEST" else "requested_due",
                value,
                certainty,
                day,
            )
            if kind == "CONFIRM":
                initial[po] = fid
            if kind == "DELAY":
                db.execute(
                    "insert into conflicts values(?,?,?,?,?)",
                    (
                        po,
                        initial[po],
                        fid,
                        "REVISED_ETA",
                        "Latest authorized promise supersedes forecast only. Contract follows approved changes.",
                    ),
                )
        return mid

    cases = []

    def notice(po, o, mid, day):
        attach(
            mid,
            po,
            "SCHEDULE",
            o["site"],
            day,
            {
                "material": o["mat"],
                "quantity": o["qty"],
                "unit": o["unit"],
                "eta": o["projected_eta"],
            },
        )
        cases.append((po, mid))

    for (
        source,
        po,
        direction,
        day,
        kind,
        raw,
    ) in db.execute("""select message_id,order_id,direction,sent,kind,body from p2.messages
 union all select null,ref,'IN',notice,'FM_REQUEST',cause from p4.relief order by 2,4,1"""):
        if kind == "FM_REQUEST":
            send(
                po,
                day,
                kind,
                "IN",
                f"We request an exceptional-event review for {po}. Our team reports {raw.lower().replace('_', ' ')}. Please advise what evidence is required.",
                role="LEGAL",
            )
            continue
        o = orders[po]
        content = raw.replace(" | ", " / ", 1).replace(" | ", ". ", 1)
        if kind == "DELAY":
            cause = o["cause"].replace("_", " ").lower()
            intro = [
                "We need to revise our delivery plan",
                "Our operations team has reported a delay",
                "Please update the expected arrival",
                "Following our earlier confirmation, we have a scheduling change",
            ][sim.draw(po, 4)]
            content = f"{intro} for {po}. A {cause} affects {o['qty']} {o['unit']} of {o['mat']}. We now expect arrival on {o['projected_eta']}. Please acknowledge receipt."
        mid = send(po, day, kind, direction, content, source)
        if kind == "DELAY":
            notice(po, o, mid, day)
            if po in changes:
                a = changes[po]
                request = (
                    f"Could you extend the deadline for {po} to {a['new_value']}?"
                    if a["kind"] == "EXTENSION"
                    else f"Could you waive the delay charges for {po}?"
                )
                send(
                    po,
                    day,
                    a["kind"] + "_REQUEST",
                    "IN",
                    request + " Please confirm your decision in writing.",
                    role="ACCOUNT",
                )
            if sim.draw(po + "/evidence", 4) == 0:
                attach(
                    mid,
                    po,
                    "PREVIOUS_SCHEDULE",
                    o["sid"],
                    day,
                    {"previous_eta": o["due"]},
                    "SUPERSEDED",
                )

            if sim.draw(po + "/ambiguous", 7) == 0:
                send(
                    po,
                    day,
                    "SCHEDULE",
                    "IN",
                    f"Regarding {po}, we may be able to send some units early next week if capacity opens up. This is provisional.",
                )
        if kind == "QUALITY":
            send(
                po,
                day,
                "QUALITY_REPLY",
                "IN",
                f"We have opened a batch investigation for {po} ({o['mat']}). Please retain the affected pieces and share the inspection record.",
                role="QUALITY",
            )
            if sim.draw(str(source), 5) == 0:
                attach(
                    mid, po, "INSPECTION", "Buyer quality", day, {"observation": raw}
                )
    for po, o in sorted(orders.items()):
        if o["source"] != "FORWARD":
            continue
        day = o["as_of"]
        if o["evidence"] == "STRESS":
            mid = send(
                po,
                day,
                "STRESS_ALERT",
                "IN",
                f"Scenario advisory for {po}. The disruption could affect {o['qty']} {o['unit']} of {o['mat']}. Estimated arrival is {o['projected_eta']}. This estimate needs confirmation.",
            )
            notice(po, o, mid, day)
        else:
            send(
                po,
                day,
                "ROUTINE",
                "IN",
                f"Order {po} is on our review list. We will confirm dispatch separately.",
            )
    # Negative controls are separate threads with no operational order.
    for i in range(300):
        tid = f"NEWS-{i:04}"
        cid = f"SUP-{i + 1:04}/ACCOUNT"
        c = contacts[cid]
        db.execute("insert into threads values(?,null,?)", (tid, c["sid"]))
        body = [
            "Our seasonal catalogue is available.",
            "Thank you for visiting our exhibition stand.",
            "Please see our office holiday calendar.",
        ][i % 3] + " [SYNTHETIC]"
        db.execute(
            "insert into messages values(null,?,null,1,'2026-12-01',?,'planning@buyer.example',?,'IN','NEWS','Company news',?,?,null,null,'INFORMATION',0)",
            (tid, c["email"], cid, body, digest(body)),
        )
    return cases
