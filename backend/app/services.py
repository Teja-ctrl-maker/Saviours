import csv
import json
import re
from hashlib import sha256
from backend import PROJECT_ROOT
from decimal import Decimal,ROUND_HALF_UP
from itertools import combinations
from datetime import datetime,timezone
from backend.app.config import HITL_EXPOSURE_THRESHOLD,HITL_CONFIDENCE_THRESHOLD
from backend.app.db import audit, save, save_approval, save_submission
DATA=PROJECT_ROOT / "data"
def money(x): return Decimal(str(x)).quantize(Decimal("0.01"),rounding=ROUND_HALF_UP)
DELAY_PATTERNS = (
    r"\bdelay(?:ed)?\s*(?:(?:by|of|is)\s+|:\s*)?(\d+)\s*days?\b",
    r"\b(\d+)-day delay\b",
    r"\b(\d+)\s*days?\s+(?:late|behind schedule|of delay)\b",
)


def extract_delay(text):
    delays = {int(value) for pattern in DELAY_PATTERNS for value in re.findall(pattern, text, re.I)}
    return next(iter(delays)) if len(delays) == 1 else None


def extract(text,name,typ,date,supplier=None,product=None,delay=None):
    supplier=supplier or (re.search(r"\bSUP-[A-Z]\b",text,re.I).group(0).upper() if re.search(r"\bSUP-[A-Z]\b",text,re.I) else None)
    product=product or (re.search(r"\bPRD-[A-Z0-9-]+\b",text,re.I).group(0).upper() if re.search(r"\bPRD-[A-Z0-9-]+\b",text,re.I) else None)

    return {"supplier_id":supplier,"product_id":product,"delay_days":delay if delay is not None else extract_delay(text),"source_name":name,"source_type":typ,"source_date":date or "1970-01-01","text":text}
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


class BackupPlanUnavailable(Exception):
    pass


class IncidentAlreadyReviewed(Exception):
    pass


def matching_orders(selected):
    return [order for order in rows("purchase_orders.csv")
            if order["supplier_id"] == selected["supplier_id"]
            and order["product_id"] == selected["product_id"] and order["status"] == "OPEN"]


def supplier_plan_options(offers, qty, deadline, original_total):
    eligible = [offer for offer in offers if int(offer["available_stock"]) > 0
                and int(offer["lead_time_days"]) <= deadline]
    allocations = [[(offer, qty)] for offer in eligible if int(offer["available_stock"]) >= qty]
    for first, second in combinations(eligible, 2):
        if first["supplier_id"] == second["supplier_id"]:
            continue
        cheap, expensive = sorted((first, second), key=lambda offer: Decimal(offer["unit_price_inr"]))
        cheap_units = min(qty - 1, int(cheap["available_stock"]))
        remaining = qty - cheap_units
        if cheap_units > 0 and remaining <= int(expensive["available_stock"]):
            allocations.append([(cheap, cheap_units), (expensive, remaining)])

    plans = {}
    for allocation in allocations:
        total = sum(Decimal(offer["unit_price_inr"]) * units for offer, units in allocation)
        delta = total - original_total
        plan = {
            "action": "SWITCH_TO_BACKUP",
            "strategy": "SINGLE_SUPPLIER" if len(allocation) == 1 else "TWO_SUPPLIER_SPLIT",
            "allocations": [
                {"supplier_id": offer["supplier_id"], "supplier_name": offer.get("supplier_name") or offer["supplier_id"],
                 "quantity": units, "unit_price": str(money(offer["unit_price_inr"]))}
                for offer, units in allocation
            ],
            "total_backup_cost": str(money(total)),
            "incremental_cost": str(money(max(delta, 0))),
            "savings": str(money(max(-delta, 0))),
            "lead_time_days": max(int(offer["lead_time_days"]) for offer, _ in allocation),
        }
        # Include the quoted terms in the ID so a stale selection cannot approve changed terms.
        plan_id = sha256(json.dumps(plan, sort_keys=True).encode()).hexdigest()
        plans[plan_id] = (total, {**plan, "plan_id": plan_id})
    return [plan for _, plan in sorted(plans.values(), key=lambda item: item[0])]


def backup_options(payload, selected, orders):
    qty = sum(int(order["quantity"]) for order in orders)
    if qty <= 0:
        return []
    original_total = sum((Decimal(order["po_value_inr"]) for order in orders), Decimal(0))
    offers = [offer for offer in rows("backup_offers.csv") if offer["product_id"] == selected["product_id"]
              and offer["supplier_id"] != selected["supplier_id"]]
    return supplier_plan_options(offers, qty, payload.required_delivery_days, original_total)


def run(payload,incident_id,oldfacts=None,approved=False,backup_plan_id=None, *, submission_key=None):
    start=datetime.now(timezone.utc)
    if oldfacts is None:
        src=[extract(payload.notice_text,payload.source_name,payload.source_type,payload.source_date,payload.supplier_id,payload.product_id,payload.delay_days)]
        src += [extract(s.text,s.source_name,s.source_type,s.source_date,s.supplier_id,s.product_id,s.delay_days) for s in payload.additional_sources]
        selected,alerts,confidence=resolve(src); facts={"selected":selected,"alerts":alerts,"confidence":confidence}
    else:facts=oldfacts;selected=facts["selected"];alerts=facts["alerts"];confidence=facts["confidence"]
    if not selected:
        if approved:
            raise BackupPlanUnavailable
        report={"incident_id":incident_id,"status":"FAILED","confidence_score":confidence,"affected_pos":[],"financial_breakdown":{},"recommended_plan":{"action":"FAILED","reason":"Could not extract supplier/product/delay"},"citations":[],"conflict_alerts":alerts,"metrics":{"latency_ms":0,"total_tokens":0,"estimated_cost_usd":0}}
        if submission_key is not None:
            return save_submission(submission_key, payload.model_dump(), facts, report)
        save(incident_id,"FAILED",payload.model_dump(),facts,report)
        return report
    pos = matching_orders(selected)
    po_value = sum((Decimal(p["po_value_inr"]) for p in pos), Decimal(0))
    if not pos:confidence=min(confidence,0.6)
    terms=contract(); parts=[penalty(p["po_value_inr"],selected["delay_days"],terms["rate"],terms["grace"],terms["cap"]) for p in pos]
    base=sum((Decimal(x["final_penalty"]) for x in parts),Decimal(0))
    options = backup_options(payload, selected, pos)
    recommendation = options[0] if options else {
        "action": "KEEP_ORIGINAL_AND_REVIEW", "strategy": "NO_FEASIBLE_BACKUP",
        "allocations": [], "lead_time_days": None, "incremental_cost": "0.00",
    }
    plan = recommendation
    if backup_plan_id == "keep-original":
        if options:
            raise BackupPlanUnavailable
    elif backup_plan_id is not None:
        plan = next((option for option in options if option["plan_id"] == backup_plan_id), None)
        if plan is None:
            raise BackupPlanUnavailable
    exposure = Decimal(plan["incremental_cost"]) if options else base
    status="PAUSED_HITL_REQUIRED" if (exposure>Decimal(str(HITL_EXPOSURE_THRESHOLD)) or confidence<HITL_CONFIDENCE_THRESHOLD) and not approved else "COMPLETED"
    report={"incident_id":incident_id,"status":status,"confidence_score":round(confidence,3),"affected_pos":[p["po_id"] for p in pos],
      "financial_breakdown":{"po_value":str(money(po_value)),"base_penalty":str(money(base)),"backup_cost":plan.get("incremental_cost","0.00"),"total_exposure":str(money(exposure)),"per_po_penalties":parts},
      "recommended_plan":recommendation,"citations":terms["citations"],"conflict_alerts":alerts,
      "metrics":{"latency_ms":round((datetime.now(timezone.utc)-start).total_seconds()*1000,2),"total_tokens":0,"estimated_cost_usd":0.0},
      "review":{"required":status=="PAUSED_HITL_REQUIRED","approved":approved}}
    if submission_key is not None:
        return save_submission(submission_key, payload.model_dump(), facts, report)
    if approved:
        report["approved_plan"] = plan
        if not save_approval(incident_id, report):
            raise IncidentAlreadyReviewed
    else:
        save(incident_id,status,payload.model_dump(),facts,report)
        audit("incident_"+status,{"incident_id":incident_id})
    return report
