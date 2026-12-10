"""Calculate per-PO INR delivery damages from linked ERP orders and arrival evidence."""

from __future__ import annotations

import argparse
from collections import Counter
import csv
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
import json
from pathlib import Path

DEFAULT_DATA = Path(__file__).resolve().parents[3] / "database" / "fixtures" / "erp_agreements"
CENT = Decimal("0.01")
ARRIVAL_BASES = {"ACTUAL_COMPLETE": "ACTUAL_BASIS", "FORECAST_COMPLETE": "PROJECTED"}


def parse_date(value):
    if not isinstance(value, str):
        raise ValueError("Use a YYYY-MM-DD calendar date in Indian Standard Time.")
    parsed = date.fromisoformat(value)
    if parsed.isoformat() != value:
        raise ValueError("Use the YYYY-MM-DD date format.")
    return parsed


def required_text(value):
    return isinstance(value, str) and bool(value.strip())


def money(value):
    return str(value.quantize(CENT, rounding=ROUND_HALF_UP))


def load_inputs(data):
    register = json.loads((data / "agreement_register.json").read_text(encoding="utf-8"))
    with (data / "erp_po_agreement_links.csv").open(encoding="utf-8", newline="") as file:
        rows = list(csv.DictReader(file))
    orders = {row["po_id"]: row for row in rows}
    if len(rows) != len(orders) or register["currency"] != "INR":
        raise ValueError("The linked ERP files have duplicate PO IDs or an invalid currency.")
    return orders, register["agreements"]


def evaluate_relief(claim, rule, late_days, po_id):
    if not isinstance(claim, dict) or claim.get("state") not in {"NO_CLAIM", "CLAIMED"}:
        return {"decision": "PENDING", "reason": "DECLARE_NO_CLAIM_OR_PROVIDE_CLAIM", "admitted_days": None}
    if claim["state"] == "NO_CLAIM":
        return {"decision": "NOT_CLAIMED", "reason": "EXPLICIT_NO_CLAIM", "admitted_days": 0}
    required = ("event", "issuer_type", "onset_date", "buyer_received_on", "evidence_ref", "affected_po_id")
    missing = [field for field in required if not required_text(claim.get(field))]
    days = claim.get("documented_attributable_days")
    if type(days) is not int or days < 0:
        missing.append("documented_attributable_days")
    if missing:
        return {"decision": "PENDING", "reason": "INCOMPLETE_CLAIM",
                "missing_or_invalid_fields": missing, "admitted_days": None}
    try:
        notice_lag = (parse_date(claim["buyer_received_on"]) - parse_date(claim["onset_date"])).days
    except ValueError:
        return {"decision": "PENDING", "reason": "INVALID_CLAIM_DATES", "admitted_days": None}
    if notice_lag < 0:
        return {"decision": "PENDING", "reason": "RECEIPT_PRECEDES_ONSET", "admitted_days": None}
    if claim["affected_po_id"] != po_id:
        return {"decision": "PENDING", "reason": "CLAIM_DOES_NOT_MATCH_PO", "admitted_days": None}
    if claim["event"] not in rule["events"]:
        decision, reason, admitted = "DENIED", "EVENT_INELIGIBLE", 0
    elif claim["issuer_type"] not in rule["evidence_issuers"]:
        decision, reason, admitted = "DENIED", "ISSUER_INELIGIBLE", 0
    elif notice_lag > rule["notice_days"]:
        decision, reason, admitted = "DENIED", "NOTICE_LATE", 0
    else:
        decision, reason, admitted = "GRANTED", "CONDITIONS_MET", min(days, late_days)
    return {
        "decision": decision, "reason": reason, "admitted_days": admitted,
        "notice_calendar_days": notice_lag, "evidence_ref": claim["evidence_ref"],
        "affected_po_id": claim["affected_po_id"],
        "event": claim["event"], "issuer_type": claim["issuer_type"],
        "onset_date": claim["onset_date"], "buyer_received_on": claim["buyer_received_on"],
        "documented_attributable_days": days,
    }


def amount_before_and_after_cap(terms, days, value):
    kind = terms["penalty_type"]
    if kind == "fixed_daily":
        rate = Decimal(terms["rate_inr"])
        return rate * days, Decimal(terms["cap_inr"]), {"daily_rate_inr": str(rate)}
    if kind == "percentage_daily":
        rate = Decimal(terms["daily_rate_fraction"])
        cap = Decimal(terms["cap_fraction"])
        return value * rate * days, value * cap, {
            "daily_rate_fraction": str(rate), "cap_fraction": str(cap), "rate_basis_inr": money(value),
        }
    if kind == "marginal_daily_tiers":
        first_rate = Decimal(terms["first_daily_rate_inr"])
        later_rate = Decimal(terms["later_daily_rate_inr"])
        first_days = min(days, terms["first_tier_days"])
        later_days = days - first_days
        return first_rate * first_days + later_rate * later_days, Decimal(terms["cap_inr"]), {
            "first_tier_days": first_days, "later_tier_days": later_days,
            "first_daily_rate_inr": str(first_rate), "later_daily_rate_inr": str(later_rate),
        }
    raise ValueError(f"Unsupported agreement penalty type: {kind}")


def calculate_order(order, agreement, evidence):
    term = agreement["terms"]
    issue_date = parse_date(order["order_date"])
    deadline = parse_date(order["delivery_deadline"])
    if (agreement["agreement_id"] != order["contract_id"] or agreement["version"] != order["agreement_version"]
            or not parse_date(agreement["effective_from"]) <= issue_date <= parse_date(agreement["effective_through"])
            or deadline < issue_date or agreement["currency"] != "INR"):
        raise ValueError(f"Agreement linkage or applicability is invalid for {order['po_id']}.")
    po_value = Decimal(order["quantity"]) * Decimal(order["unit_price_inr"])
    if money(po_value) != order["original_order_value_inr"]:
        raise ValueError(f"Original PO value and the linked ERP fields differ for {order['po_id']}.")
    result = {
        "po_id": order["po_id"], "erp_source_sheet": order["source_sheet"], "erp_excel_row": int(order["excel_row"]),
        "erp_order_status": order["status"], "agreement_id": agreement["agreement_id"],
        "agreement_version": agreement["version"], "currency": "INR", "committed_deadline": deadline.isoformat(),
        "original_order_value_inr": money(po_value), "agreement_pdf": agreement["agreement_pdf"],
        "clause_references": agreement["clause_references"], "status": "PENDING_ARRIVAL_EVIDENCE",
        "penalty_inr": None,
    }
    if not evidence:
        return result
    basis = evidence.get("arrival_basis")
    if basis not in ARRIVAL_BASES or not required_text(evidence.get("arrival_date")) or not required_text(evidence.get("arrival_evidence_ref")):
        result["reason"] = "COMPLETE_DELIVERY_DATE_BASIS_AND_EVIDENCE_REF_REQUIRED"
        return result
    try:
        arrival_date = parse_date(evidence["arrival_date"])
        if arrival_date < issue_date:
            raise ValueError("Arrival precedes PO issue.")
    except ValueError:
        return dict(result, status="INVALID_ARRIVAL_EVIDENCE", reason="INVALID_ARRIVAL_DATE_OR_ARRIVAL_PRECEDES_PO")
    late_days = max(0, (arrival_date - deadline).days)
    relief = evaluate_relief(evidence.get("force_majeure"), term["force_majeure"], late_days, order["po_id"])
    result.update(
        arrival_date=arrival_date.isoformat(), arrival_basis=basis, arrival_evidence_ref=evidence["arrival_evidence_ref"],
        late_calendar_days=late_days, force_majeure=relief,
    )
    if relief["decision"] == "PENDING":
        result["status"] = "PENDING_FORCE_MAJEURE_EVIDENCE"
        return result
    grace = term["grace_days"]
    chargeable = max(0, late_days - relief["admitted_days"] - grace)
    uncapped, cap, applied_terms = amount_before_and_after_cap(term, chargeable, po_value)
    result.update(
        status=ARRIVAL_BASES[basis], grace_days=grace, chargeable_days=chargeable,
        formula_inputs=applied_terms, uncapped_inr=format(uncapped, "f"), cap_inr=format(cap, "f"),
        cap_applied=uncapped > cap, rounding="HALF_UP_TO_INR_0.01", penalty_inr=money(min(uncapped, cap)),
    )
    return result


def fetch_evidence(path):
    if path is None:
        return {}
    body = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(body, dict) or not isinstance(body.get("evidence"), list):
        raise ValueError("Expected an object with an evidence array.")
    result = {}
    for row in body["evidence"]:
        if not isinstance(row, dict) or not required_text(row.get("po_id")) or row["po_id"] in result:
            raise ValueError("Every evidence row needs a unique po_id.")
        result[row["po_id"]] = row
    return result


def run(data, evidence_path, output, all_orders=False):
    orders, agreements = load_inputs(data)
    evidence = fetch_evidence(evidence_path)
    unknown = sorted(evidence.keys() - orders.keys())
    if unknown:
        raise ValueError(f"Evidence refers to unknown purchase orders: {', '.join(unknown)}")
    selected = orders if all_orders or evidence_path is None else evidence
    rows = [
        calculate_order(orders[po], agreements[orders[po]["contract_id"]], evidence.get(po))
        for po in selected
    ]
    report = {"currency": "INR", "processed_orders": len(rows),
              "evidence_file": evidence_path.name if evidence_path else None,
              "status_counts": dict(Counter(row["status"] for row in rows)), "orders": rows}
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, indent=2, ensure_ascii=True) + "\n", encoding="utf-8")
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=DEFAULT_DATA)
    parser.add_argument("--evidence", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--all-orders", action="store_true", help="Include orders without supplied evidence.")
    args = parser.parse_args()
    report = run(args.data, args.evidence, args.output, args.all_orders)
    print(json.dumps({key: value for key, value in report.items() if key != "orders"}, indent=2))
