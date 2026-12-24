"""Cross-check synthetic communication evidence, forecasts, permissions and final outcome isolation."""

from hashlib import sha256

if __package__:
    from . import supplier_contacts as directory
else:
    import supplier_contacts as directory
CHECKS = {
    "foreign keys": "pragma main.foreign_key_check",
    "message coverage": """select message_id,order_id,sent,direction,kind from p2.messages except select source_id,po,day,direction,kind from messages join threads using(thread) where source_id is not null""",
    "message identity": """select m.mid from messages m join threads t using(thread) left join p6.contacts c on c.id=m.contact
 where c.sid is not t.sid or m.day not between c.start and c.expiry or (m.direction='IN' and sender!=c.email) or (m.direction='OUT' and recipient!=c.email) or sender not like '%.example' or recipient not like '%.example'""",
    "authority scope": """select m.mid from messages m join threads t using(thread) join p5.purchase_orders p using(po)
 left join p6.authority a on a.contact=m.contact and a.action=m.authority where m.authority is not null and
 (a.contact is null or a.scope not in (p.site,p.sid) or m.day not between valid_from and valid_to)""",
    "thread history": """select m.mid from messages m left join messages a on a.mid=m.parent where
 (m.parent is null)!=(m.seq=1) or m.thread!=a.thread or m.seq!=a.seq+1 or m.day<a.day""",
    "document linkage": """select did from documents d join messages using(mid) join threads t using(thread) where d.po!=t.po or issued>received or received!=day""",
    "extractive facts": """select fid from facts f join messages m using(mid) left join documents d using(did)
 where substr(case when f.did is null then m.body else d.content end,start_pos+1,end_pos-start_pos) is not quote
 or quote!=value or (d.mid is not null and d.mid!=m.mid) or f.known!=m.day""",
    "date conflicts": """select po from conflicts c join facts a on prior_fact=a.fid join facts b on current_fact=b.fid
 join p5.impacts i using(po) where a.value!=previous_promise or b.value!=latest_promise or a.known>b.known or b.known!=as_of""",
    "coverage": "select po from p5.impacts where affected>0 except select po from incidents",
    "event trace": "select po,event from p5.links except select po,event from incident_events join incidents using(incident)",
    "assessment timing": """select i.incident from incidents i join p5.impacts x using(po) join messages m on m.mid=i.mid
 where i.day!=as_of or i.eta!=projected_eta or i.legal_due!=x.legal_due or i.day!=m.day or i.decision_due<i.day""",
    "no future communications": "select incident from source_evidence join incidents using(incident) where known>day",
    "opening stock": """select incident from inventory x left join p3.balances b on b.mat=x.mat and b.plant=x.plant and b.day=date(x.as_of,'-1 day')
 where x.released is not b.released or x.hold!=b.hold or x.backlog!=b.backlog or x.safety!=b.safety""",
    "shortage identity": """select incident from daily where incremental!=max(0,-disrupted)-max(0,-baseline) or disrupted>baseline or incremental<0""",
    "peak shortage": """select incident from inventory join (select incident,max(incremental) peak,sum(demand) d,sum(inbound) supply from daily group by incident) using(incident)
 where incremental_gap!=peak or demand!=d or other_supply!=supply""",
    "job provenance": """select c.incident from customer_impact c join incidents i using(incident) join inventory v using(incident) left join p3.jobs j on c.job=j.job
 left join p3.sales s on s.so=c.so left join p3.requirements r on r.job=c.job and r.mat=v.mat where j.so is not c.so or c.customer!=s.customer or s.placed>i.day or units>j.qty or material_gap>r.gross or r.need_date is not c.need_date""",
    "customer allocation": """select incident from inventory join (select incident,sum(material_gap) total from customer_impact group by incident) using(incident) where total>incremental_gap""",
    "contract citation": """select incident from assessments a join incidents i using(incident) join p5.purchase_orders p using(po)
 left join p4.clauses c on c.doc=a.doc and c.section=a.section where a.doc!=p.doc or c.page is not a.page or c.visible_from>i.day""",
    "financial reconciliation": """select incident from assessments left join (select incident,sum(idle_paise) loss,sum(penalty) penalties,sum(margin_at_risk) margins from customer_impact group by incident) using(incident)
 where gross!=idle_cost+customer_liability or net!=gross-realized_recovery or gross<0 or realized_recovery!=0 or idle_cost!=coalesce(loss,0) or customer_liability!=coalesce(penalties,0) or margin_at_risk!=coalesce(margins,0)""",
    "backup requirements": """select id from options o join inventory v using(incident) join incidents i using(incident) join p5.purchase_orders p using(po)
 left join p3.suppliers s on s.cap=o.cap where action='BACKUP' and (s.sid is not o.supplier or s.site is not o.site or s.plant!=v.plant or s.mat!=v.mat or o.qty<s.moq or o.qty%s.pack!=0 or o.supplier=p.sid or o.purchase!=s.price*o.qty or (o.chosen=1 and o.available_day>first_gap))""",
    "option selection": """select incident from options group by incident having sum(chosen)!=1 or max(case when chosen then total end)!=min(case when status in ('BASELINE','CONDITIONAL') then total end)""",
    "review gates": """select d.incident from decisions d join incidents i using(incident) join assessments a using(incident) join options o on d.recommended=o.id
 where i.incident!=o.incident or o.chosen!=1 or o.status not in ('BASELINE','CONDITIONAL') or
 ((a.gross>85000000 or confidence<0.85 or action='BACKUP') and review=0) or (review and selected is not null)""",
    "amendment evidence": """select ref,kind,known,status from p4.amendments join incidents on ref=po except select source,kind,decided,decision from reviews""",
    "future isolation": """select incident from outcomes join incidents using(incident) where scenario!='REPLAY' and (actual_arrival is not null or assessed is not null or recovered is not null or resolution!='UNOBSERVED')""",
    "actual results": """select incident from outcomes o join incidents i using(incident) join p5.purchase_orders p using(po)
 where scenario='REPLAY' and (o.actual_arrival is not p.completed or o.rejected!=p.rejected or o.accepted!=p.accepted or assessed is not delay_paise)""",
    "draft safety": """select incident from drafts d join incidents i using(incident) where d.status!='DRAFT_ONLY' or approval_required!=1 or recipient not like '%.example' or instr(body,po)=0 or instr(body,legal_due)=0 or instr(body,eta)=0""",
    "evaluation labels": """select incident from evaluation e join incidents i using(incident) join p5.purchase_orders p on i.po=p.po join assessments a using(incident) join decisions d using(incident)
 where e.po!=i.po or e.quantity!=p.qty or e.expected_supplier!=p.sid or e.penalty!=a.supplier_potential or e.review!=d.review or e.option_id!=d.recommended or e.eta!=i.eta""",
    "unallocated costs": """select incident from cost_scope c join decisions d using(incident) join inventory v using(incident)
 left join (select incident,sum(material_gap) n from customer_impact group by incident) using(incident)
 where c.unallocated_qty!=v.incremental_gap-coalesce(n,0) or ((unallocated_qty>0 or truncated) and (review=0 or estimate_status!='PARTIAL'))""",
    "receipts": """select incident from outcomes o left join (select incident,sum(paise) amount from claim_events where status='RECOVERED' group by incident) using(incident)
 where source='P3_P4' and recovered!=coalesce(amount,0)""",
    "followup permission": """select incident from followups where status!='DRAFT_ONLY' or recipient not like '%.example'""",
    "test separation": """select t.thread from evaluation e join messages m using(mid) join threads t using(thread) group by t.thread having count(distinct split)>1""",
}


def validate(db):
    directory.check(db, CHECKS)
    for table, col, checksum in [
        ("messages", "body", "hash"),
        ("documents", "content", "sha256"),
    ]:
        for text, digest in db.execute(f"select {col},{checksum} from {table}"):
            if sha256(text.encode()).hexdigest() != digest:
                raise ValueError(table + " hash")
    counts = {
        t: db.execute("select count(*) from main." + t).fetchone()[0]
        for t in [
            "threads",
            "messages",
            "documents",
            "facts",
            "conflicts",
            "incidents",
            "incident_events",
            "history",
            "inventory",
            "daily",
            "customer_impact",
            "assessments",
            "options",
            "mitigation_screen",
            "decisions",
            "reviews",
            "drafts",
            "followups",
            "outcomes",
            "delivery_outcomes",
            "cost_scope",
            "claim_events",
            "evaluation",
        ]
    }
    for t in [
        "incidents",
        "inventory",
        "assessments",
        "decisions",
        "drafts",
        "outcomes",
    ]:
        if counts[t] != 9241:
            raise ValueError((t, counts[t]))
    if counts["evaluation"] != 9541 or counts["conflicts"] != 8920:
        raise ValueError("label coverage")
    return counts
