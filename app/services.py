import re,csv,os
from pathlib import Path
from decimal import Decimal,ROUND_HALF_UP
from itertools import combinations
from datetime import datetime,timezone
from app.config import HITL_EXPOSURE_THRESHOLD,HITL_CONFIDENCE_THRESHOLD
from app.db import save,audit
DATA=Path(__file__).resolve().parents[1]/"data"
def money(x): return Decimal(str(x)).quantize(Decimal("0.01"),rounding=ROUND_HALF_UP)
def extract(text,name,typ,date,supplier=None,product=None,delay=None):
    supplier=supplier or (re.search(r"\bSUP-[A-Z]\b",text,re.I).group(0).upper() if re.search(r"\bSUP-[A-Z]\b",text,re.I) else None)
    product=product or (re.search(r"\bPRD-[A-Z0-9-]+\b",text,re.I).group(0).upper() if re.search(r"\bPRD-[A-Z0-9-]+\b",text,re.I) else None)
    m=re.search(r"(\d+)\s*days?",text,re.I)
    return {"supplier_id":supplier,"product_id":product,"delay_days":delay if delay is not None else (int(m.group(1)) if m else None),"source_name":name,"source_type":typ,"source_date":date or "1970-01-01","text":text}
def resolve(src):
    rank={"OFFICIAL":4,"ERP":3,"SUPPLIER":2,"UNVERIFIED":1}
    good=[x for x in src if x["supplier_id"] and x["product_id"] and x["delay_days"] is not None]
    if not good:return None,[],0.4
    good.sort(key=lambda x:(rank[x["source_type"]],x["source_date"]),reverse=True); winner=good[0]; alerts=[]
    for other in good[1:]:
        diff={k:{"selected":winner[k],"other":other[k]} for k in ("supplier_id","product_id","delay_days") if winner[k]!=other[k]}
        if diff:alerts.append({"selected_source":winner["source_name"],"other_source":other["source_name"],"differences":diff,"resolution":"Higher authority, then newer date"})
    conf=0.94 if winner["source_type"] in ("OFFICIAL","ERP") else 0.78
    if alerts:conf=min(conf,0.78)
    return winner,alerts,conf
def rows(name):
    with open(DATA/name,encoding="utf-8",newline="") as f:return list(csv.DictReader(f))
def contract():
    p=DATA/"contracts"/"DEMO_MSA_SUP_B.txt"; t=p.read_text(encoding="utf-8")
    def num(pattern,default):
        m=re.search(pattern,t,re.I);return m.group(1) if m else default
    quote=" ".join(t.split())[:600]
    return {"rate":num(r"daily penalty:\s*([0-9.]+)","2"),"grace":int(num(r"grace period:\s*(\d+)","2")),"cap":num(r"penalty cap:\s*([0-9.]+)","10"),"fm":int(num(r"force majeure allowance:\s*(\d+)","0")),"citations":[{"doc_name":p.name,"section":"SECTION 1 - SERVICE LEVEL AND DELAY PENALTY","verbatim_quote":quote}]}
def penalty(value,delay,rate,grace,cap,fm=False,fm_days=0):
    charge=max(int(delay)-int(grace)-(int(fm_days) if fm else 0),0)
    raw=Decimal(str(value))*Decimal(str(rate))/100*charge
    return {"chargeable_days":charge,"final_penalty":str(money(min(raw,Decimal(str(value))*Decimal(str(cap))/100)))}
def supplier_plan(offers,qty,deadline,original_unit):
    valid=[o for o in offers if int(o["available_stock"])>0 and int(o["lead_time_days"])<=deadline]; plans=[]
    for o in valid:
        if int(o["available_stock"])>=qty:
            total=Decimal(o["unit_price_inr"])*qty; plans.append((total,"SINGLE_SUPPLIER",[(o,qty)],int(o["lead_time_days"])))
    for a,b in combinations(valid,2):
        if int(a["available_stock"])+int(b["available_stock"])<qty:continue
        cheap,exp=sorted([a,b],key=lambda x:Decimal(x["unit_price_inr"]))
        q1=min(qty,int(cheap["available_stock"]));q2=qty-q1
        total=Decimal(cheap["unit_price_inr"])*q1+Decimal(exp["unit_price_inr"])*q2
        plans.append((total,"TWO_SUPPLIER_SPLIT",[(cheap,q1),(exp,q2)],max(int(cheap["lead_time_days"]),int(exp["lead_time_days"]))))
    if not plans:return None
    total,strategy,alloc,lead=min(plans,key=lambda x:x[0]); delta=total-Decimal(str(original_unit))*qty
    return {"action":"SWITCH_TO_BACKUP","strategy":strategy,"allocations":[{"supplier_id":o["supplier_id"],"quantity":q,"unit_price":str(money(o["unit_price_inr"]))} for o,q in alloc],"total_backup_cost":str(money(total)),"incremental_cost":str(money(max(delta,0))),"savings":str(money(max(-delta,0))),"lead_time_days":lead}
def run(payload,incident_id,oldfacts=None,approved=False):
    start=datetime.now(timezone.utc)
    if oldfacts is None:
        src=[extract(payload.notice_text,payload.source_name,payload.source_type,payload.source_date,payload.supplier_id,payload.product_id,payload.delay_days)]
        src += [extract(s.text,s.source_name,s.source_type,s.source_date,s.supplier_id,s.product_id,s.delay_days) for s in payload.additional_sources]
        selected,alerts,confidence=resolve(src); facts={"selected":selected,"alerts":alerts,"confidence":confidence}
    else:facts=oldfacts;selected=facts["selected"];alerts=facts["alerts"];confidence=facts["confidence"]
    if not selected:
        report={"incident_id":incident_id,"status":"FAILED","confidence_score":confidence,"affected_pos":[],"financial_breakdown":{},"recommended_plan":{"action":"FAILED","reason":"Could not extract supplier/product/delay"},"citations":[],"conflict_alerts":alerts,"metrics":{"latency_ms":0,"total_tokens":0,"estimated_cost_usd":0}}
        save(incident_id,"FAILED",payload.model_dump(),facts,report);return report
    pos=[p for p in rows("purchase_orders.csv") if p["supplier_id"]==selected["supplier_id"] and p["product_id"]==selected["product_id"] and p["status"]=="OPEN"]
    po_value=sum((Decimal(p["po_value_inr"]) for p in pos),Decimal(0));qty=sum(int(p["quantity"]) for p in pos)
    if not pos:confidence=min(confidence,0.6)
    terms=contract(); parts=[penalty(p["po_value_inr"],selected["delay_days"],terms["rate"],terms["grace"],terms["cap"]) for p in pos]
    base=sum((Decimal(x["final_penalty"]) for x in parts),Decimal(0))
    offers=[o for o in rows("backup_offers.csv") if o["product_id"]==selected["product_id"] and o["supplier_id"]!=selected["supplier_id"]]
    avg=po_value/qty if qty else Decimal(0); plan=supplier_plan(offers,qty,payload.required_delivery_days,avg) if qty else None
    exposure=Decimal(plan["incremental_cost"]) if plan else base
    if not plan:plan={"action":"KEEP_ORIGINAL_AND_REVIEW","strategy":"NO_FEASIBLE_BACKUP","allocations":[],"lead_time_days":None,"incremental_cost":"0.00"}
    status="PAUSED_HITL_REQUIRED" if (exposure>Decimal(str(HITL_EXPOSURE_THRESHOLD)) or confidence<HITL_CONFIDENCE_THRESHOLD) and not approved else "COMPLETED"
    report={"incident_id":incident_id,"status":status,"confidence_score":round(confidence,3),"affected_pos":[p["po_id"] for p in pos],
      "financial_breakdown":{"po_value":str(money(po_value)),"base_penalty":str(money(base)),"backup_cost":plan.get("incremental_cost","0.00"),"total_exposure":str(money(exposure)),"per_po_penalties":parts},
      "recommended_plan":plan,"citations":terms["citations"],"conflict_alerts":alerts,
      "metrics":{"latency_ms":round((datetime.now(timezone.utc)-start).total_seconds()*1000,2),"total_tokens":0,"estimated_cost_usd":0.0},
      "review":{"required":status=="PAUSED_HITL_REQUIRED","approved":approved}}
    save(incident_id,status,payload.model_dump(),facts,report);audit("incident_"+status,{"incident_id":incident_id})
    return report
