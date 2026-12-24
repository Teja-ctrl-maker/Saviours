"""Reject broken links, temporal leaks and accounting errors before publication."""

from collections import defaultdict

if __package__:
    from . import contract_rules as r
else:
    import contract_rules as r

CHECKS = {
    "foreign keys": "pragma foreign_key_check",
    "party coverage": """select supplier_id from p2.commercial_terms except select party from agreements where side='BUY'""",
    "commercial terms": """select supplier_id,buyer,since,payment_days,discount_bp,reservation_pct,advance_pct from p2.commercial_terms except select party,buyer,start,payment_days,discount_bp,reservation_pct,advance_pct from agreements""",
    "customer terms": """select customer,priority,partial_allowed,terms_days from p3.customers except select party,priority,partial_allowed,payment_days from agreements""",
    "version precedence": """select ref from main.orders join versions v using(doc) join agreements using(id)
where placed<start or placed<known or placed not between valid_from and valid_to or exists(select 1 from versions w where w.id=v.id and w.doc!=v.doc and placed between w.valid_from and w.valid_to and w.known<=placed)""",
    "purchases": """select po,sid,plant,site,mat,ordered,due,qty,paise,source from p3.purchases except select ref,party,plant,site,item,placed,due,qty,price,source from main.orders join versions using(doc) join agreements using(id)""",
    "historical pricing": """select order_id,capability,ordered_on,due,qty,unit_paise from p2.orders join p2.quotes using(order_id) except select ref,cap,placed,due,qty,price from main.orders""",
    "forward sourcing": "select po,cap from p3.replenishment except select ref,cap from main.orders",
    "approved schedule": """select ref from main.orders o join versions v using(doc) join agreements a using(id) left join procurement p using(cap) left join certificate_scope c using(cap)
where side='BUY' and (p.party is not a.party or o.plant is not p.plant or o.site is not p.site or item is not mat or placed not between approved_from and approved_until or certificate is null or status!='ISSUED' or placed not between c.valid_from and c.valid_to or qty<moq or qty%pack!=0)""",
    "sales and BOM": """select s.so,customer,sku,plant,job,revision,placed,due,s.qty,s.price from p3.sales s join p3.jobs using(so) join p3.products using(sku) except select ref,party,item,plant,job,o.revision,placed,due,qty,price from main.orders o join versions using(doc) join agreements using(id)""",
    "production trace": """select po,lot,day,job,so,consumed from p3.supply_chain_impact except select po,lot,day,job,so,consumed from order_chain""",
    "shipment evidence": "select order_id,arrival,qty,rejected,order_id||'/'||batch from p2.shipments except select * from milestones",
    "dispatch evidence": "select so,day,sum(d.qty) from p3.deliveries d join p3.jobs using(job) group by so,day except select ref,day,qty from milestones",
    "payment deadlines": """select ref from payment_review join p2.invoices on ref=order_id join versions using(doc) join agreements using(id) where date(issued,'+'||payment_days||' days')!=deadline or paid is not observed""",
    "valid changes": """select ref from amendments join main.orders using(ref) where requested<placed or effective<requested or known> '2027-06-30' or old_value!=due or (status='APPROVED' and (known>due or approver is null))""",
    "deadline resolution": """select ref from main.orders left join amendments using(ref) join results using(ref) where deadline is not case when status='APPROVED' then new_value else due end""",
    "balances": """select ref from results join main.orders using(ref) left join (select ref,sum(qty) n,sum(rejected) bad,max(day) last from milestones group by ref) using(ref)
where remaining<0 or remaining!=qty-coalesce(n,0) or rejected!=coalesce(bad,0) or completed is not case when remaining=0 then last end or assessment>'2027-06-30' or (assessed is null)!=(state in ('OPEN','EVIDENCE_REQUIRED')) or (remaining>0)!=(state='OPEN')""",
    "site and event evidence": """select ref from relief r join main.orders o using(ref) join p2.disruptions d using(event_id) left join p2.connections c on c.site=r.site and node=source_id
 where r.site!=o.site or cause!=event_type or onset!=started or (admitted>0 and (c.node is null or notice<placed or admitted>max(0,julianday(date(onset,'+'||duration_days||' days'))-julianday(placed))))""",
    "annual caps": "select * from annual_usage where used>ceiling",
    "no duplicate service remedy": """select ref from sla s join main.orders using(doc) join results using(ref) where credit>0 and substr(deadline,1,7)=month and results.state='CLOSED' and excused=0 and (assessed>0 or rejected>0)""",
    "sla sample": """select doc from sla join versions using(doc) where (samples<5)!=(state='INSUFFICIENT') or samples>=5 and (state='FAIL')!=(sla.otif_bp<versions.otif_bp or quality_bp<9800)""",
    "obligation evidence": "select ref from obligations join main.orders using(ref) left join clauses using(doc,section) where body is null or observed>'2027-06-30' or (state='MET' and observed is null)",
    "amendment visibility": "select ref from amendments join main.orders using(ref) left join clauses on clauses.doc=orders.doc and title=ref where visible_from is not known",
    "references": "select a.doc from clauses a left join clauses b on a.doc=b.doc and a.cross_ref=b.section where a.cross_ref is not null and b.section is null",
    "claim history": """select claim from events e join claims using(claim) where day>'2027-06-30' or day<opened or e.amount<0 or e.amount>claims.amount or (status='SUBMITTED' and day>date(opened,'+30 days')) or exists(select 1 from events x where x.claim=e.claim and x.seq<e.seq and (x.day>e.day or x.amount<e.amount))""",
    "claim coverage": "select ref,assessed from results where assessed>0 except select ref,amount from claims where kind='delay'",
    "realized recoveries": "select claim,day,amount from events where status='RECOVERED' except select entry,day,amount from ledger where category='RECOVERED'",
    "unsupported recovery": "select entry,day,amount from ledger where category='RECOVERED' except select claim,day,amount from events where status='RECOVERED'",
    "customer liability": "select claim,opened,amount from claims join versions using(doc) join agreements using(id) where side='SALE' except select entry,day,amount from ledger where category='CUSTOMER_ASSESSED'",
    "operating costs": "select day,plant,modeled_cost_paise from p3.daily_exposure where modeled_cost_paise>0 except select day,plant,sum(amount) from ledger where category in ('PREMIUM','IDLE','TRANSFER') group by day,plant",
    "evidence exclusions": "select ref from evidence_review where award is not null",
    "benchmark separation": "select po from benchmark join main.orders on po=ref where ref is not null or po is null",
    "benchmark mapping": "select po,contract,version,b.deadline,revised_arrival,incremental_gap from p3.benchmark_stress join p2.benchmark_links b on po=po_id except select po,contract,revision,deadline,revised,gap from benchmark",
    "mitigation permissions": "select * from gated_options where decision!='REVIEW'",
}


def validate(db):
    if db.execute("pragma integrity_check").fetchone()[0] != "ok":
        raise ValueError("integrity")
    for name, sql in CHECKS.items():
        row = db.execute(sql).fetchone()
        if row:
            raise ValueError((name, tuple(row)))
    counts = {
        name: db.execute(f"select count(*) from main.{name}").fetchone()[0]
        for name in (
            "agreements",
            "templates",
            "versions",
            "orders",
            "documents",
            "clauses",
            "amendments",
            "obligations",
            "results",
            "sla",
            "relief",
            "claims",
            "events",
            "benchmark",
            "gated_options",
            "ledger",
            "order_chain",
            "permissions",
        )
    }
    for name, expected in {
        "agreements": 620,
        "templates": 24,
        "versions": 1240,
        "documents": 1240,
        "orders": 77849,
        "results": 77849,
        "benchmark": 1500,
        "gated_options": 164,
    }.items():
        if counts[name] != expected:
            raise ValueError(name)
    for a in db.execute(
        "select * from relief join results using(ref) join main.orders using(ref) join versions using(doc)"
    ):
        result = r.decide(
            a["cause"],
            a["issuer"],
            a["onset"],
            a["notice"],
            a["notice_days"],
            a["attributable"],
            a["late"],
            a["mitigation"],
        )
        if result != (a["decision"], a["admitted"]) or a["admitted"] != a["excused"]:
            raise ValueError(a["ref"])
    parts = defaultdict(list)
    for ref, d, n in db.execute("select ref,day,qty from milestones order by day"):
        parts[ref].append((d, n))
    used = defaultdict(int)
    for v in db.execute(
        """select * from results join main.orders using(ref) join versions using(doc) join agreements using(id) where assessed is not null order by assessment,ref"""
    ):
        key = v["id"], v["assessment"][:4]
        ref = v["ref"]
        days, raw, cap, value = (
            (0, 0, 0, 0)
            if v["state"] == "WAIVED"
            else r.damages(
                v,
                v["qty"],
                v["price"],
                v["deadline"],
                parts[ref],
                v["excused"],
                v["partial_allowed"],
            )
        )
        value = min(v["annual_cap"] - used[key], value)
        if (days, raw, cap, value) != (
            v["charge_days"],
            v["raw_paise"],
            v["line_limit"],
            v["assessed"],
        ):
            raise ValueError(ref)
        used[key] += value
    return counts
