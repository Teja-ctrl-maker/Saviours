"""Re-price an intake shortfall against the offers known at a later review."""

from backend.sourcing_demo.scripts import phase6, sourcing_optimizer


def compare(db, order, day):
    if not (phase6.OUT / phase6.DB).is_file():
        return {"status": "DATA_UNAVAILABLE", "as_of": day}
    needs = []
    high = 0
    for date, gap in db.execute("select day,incremental from temp.daily order by day"):
        if gap > high:
            needs.append((date, gap))
            high = gap
    result = dict(
        as_of=day, allocations=[], unfilled=high, spend_paise=None, eligible_quotes=0
    )
    if not needs:
        return dict(result, status="NO_SHORTAGE", spend_paise=0)
    if day >= needs[0][0]:
        return dict(result, status="REASSESS_INVENTORY")
    db.execute(
        "attach ? as sourcing", ((phase6.OUT / phase6.DB).as_uri() + "?mode=ro",)
    )
    offers = [
        dict(r)
        for r in db.execute(
            """
      select r.id rfq,q.revision,a.sid,a.site,s.legal_name,a.moq,a.pack,q.qty,
             q.price,q.freight,q.usable,q.issued,q.expires
      from sourcing.requirements x join sourcing.rfqs r using(incident)
      join sourcing.permissions p using(incident)
      join sourcing.candidates c on c.incident=r.incident and c.cap=r.cap
      join sourcing.qualifications a on a.cap=r.cap
      join p2.suppliers s on s.supplier_id=a.sid
      join sourcing.quotes q on q.rfq=r.id
      where x.po=:po and x.day=:as_of and x.doc=:doc and x.sid=:sid
        and p.backup='REVIEW' and c.eligible=1 and a.sid<>:sid
        and a.mat=:mat and a.plant=:plant and a.status='ISSUED'
        and r.status='OFFERED' and r.issued<=:day and q.issued<=:day
        and q.revision=(select max(z.revision) from sourcing.quotes z where z.rfq=r.id and z.issued<=:day)
        and :day<=q.expires and :day<=q.dispatch and q.usable<=:last
        and :day>=max(a.approved_from,a.valid_from) and q.usable<=min(a.approved_until,a.valid_to)
        and q.qty<=q.available and q.qty>=a.moq and q.qty%a.pack=0
        order by r.id""",
            dict(order, day=day, last=needs[-1][0]),
        )
    ]
    result["eligible_quotes"] = len(offers)
    if not offers:
        return dict(result, status="REQUEST_QUOTES")
    try:
        allocation, _ = sourcing_optimizer.solve(offers, needs)
    except ImportError:
        return dict(result, status="SOLVER_UNAVAILABLE")
    missing, total = sourcing_optimizer.score(offers, allocation, needs)
    for offer, n in zip(offers, allocation):
        if n:
            if not offer["moq"] <= n <= offer["qty"] or n % offer["pack"]:
                raise ValueError("Infeasible order quantity")
            result["allocations"].append(
                dict(offer, units=n, landed_paise=n * offer["price"] + offer["freight"])
            )
    return dict(
        result,
        status="PARTIAL" if missing else "REVIEW",
        unfilled=missing,
        spend_paise=total,
    )
