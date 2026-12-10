"""Select the lowest-cost on-time alternate supply plan from synthetic evidence."""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import date
from itertools import combinations
import json
from pathlib import Path

DATA = Path(__file__).resolve().parents[3] / "SupplyGuard_Alternate_Suppliers" / "data" / "alternate_suppliers"


def parse_date(value):
    parsed = date.fromisoformat(value)
    if parsed.isoformat() != value:
        raise ValueError("Expected a YYYY-MM-DD calendar date.")
    return parsed


def rejection_reasons(scenario, offer):
    reasons = []
    if offer["scenario_id"] != scenario["scenario_id"]:
        reasons.append("SCENARIO_MISMATCH")
    if offer["supplier_id"] == scenario["incumbent_supplier_id"]:
        reasons.append("INCUMBENT_SUPPLIER")
    if offer["material_id"] != scenario["material_id"]:
        reasons.append("WRONG_MATERIAL")
    if offer["plant_id"] != scenario["plant_id"]:
        reasons.append("WRONG_PLANT")
    if offer["currency"] != "INR":
        reasons.append("WRONG_CURRENCY")
    if offer["service_status"] != "CONFIRMED":
        reasons.append("PLANT_SERVICE_UNCONFIRMED")
    if offer["confirmed_units"] <= 0:
        reasons.append("NO_CONFIRMED_STOCK")
    as_of = scenario["as_of_ist"]
    if offer["observed_on"] > as_of:
        reasons.append("FUTURE_OBSERVATION")
    if min(offer["source_quote_valid_until"], offer["hold_valid_until"]) < as_of:
        reasons.append("OFFER_EXPIRED")
    eta = offer["promised_arrival"]
    if eta is None:
        reasons.append("MISSING_ARRIVAL")
    elif eta < as_of:
        reasons.append("ARRIVAL_BEFORE_DECISION")
    elif eta > scenario["delivery_deadline"]:
        reasons.append("LATE_ARRIVAL")
    return reasons


def allocate_rows(offers, quantities):
    rows = []
    for offer, units in zip(offers, quantities, strict=True):
        rows.append({
            "quote_id": offer["quote_id"], "supplier_id": offer["supplier_id"], "company_name": offer["company_name"],
            "units": units, "arrival_date": offer["promised_arrival"], "unit_price_paise": offer["unit_price_paise"],
            "fixed_freight_paise": offer["fixed_freight_paise"],
            "landed_cost_paise": units * offer["unit_price_paise"] + offer["fixed_freight_paise"],
        })
    return rows


def cheapest_plan(eligible, demand):
    best = None
    for supplier_count in (1, 2):
        for group in combinations(eligible, supplier_count):
            a = group[0]
            if supplier_count == 1:
                if a["confirmed_units"] < demand:
                    continue
                quantities = (demand,)
            else:
                b = group[1]
                if a["supplier_id"] == b["supplier_id"]:
                    continue
                low = max(1, demand - b["confirmed_units"])
                high = min(a["confirmed_units"], demand - 1)
                if low > high:
                    continue
                # With fixed shipment charges, the minimum for a pair is at one end of this interval.
                units_a = high if a["unit_price_paise"] < b["unit_price_paise"] else low
                quantities = (units_a, demand - units_a)
            cost = sum(q["unit_price_paise"] * n + q["fixed_freight_paise"] for q, n in zip(group, quantities))
            arrival = max(q["promised_arrival"] for q in group)
            quote_key = tuple((q["supplier_id"], q["quote_id"]) for q in group)
            rank = (cost, arrival, supplier_count, quote_key, quantities)
            if best is None or rank < best[0]:
                best = (rank, group, quantities)
    return best


def select_plan(scenario, offers):
    as_of = parse_date(scenario["as_of_ist"])
    deadline = parse_date(scenario["delivery_deadline"])
    if parse_date(scenario["incumbent_revised_arrival"]) <= deadline:
        raise ValueError("Alternate-sourcing scenario requires an incumbent forecast beyond the PO deadline.")
    demand = scenario["units_to_source"]
    if demand <= 0 or parse_date(scenario["order_date"]) > as_of:
        raise ValueError("Supply demand must be positive and the order must exist on the decision date.")
    quote_ids = set()
    eligible, rejected = [], Counter()
    for offer in offers:
        if offer["quote_id"] in quote_ids:
            raise ValueError(f"Duplicate quote in the scenario: {offer['quote_id']}")
        quote_ids.add(offer["quote_id"])
        if any(offer[field] < 0 for field in ("confirmed_units", "unit_price_paise", "fixed_freight_paise")):
            raise ValueError(f"Negative capacity or cost in {offer['quote_id']}")
        reasons = rejection_reasons(scenario, offer)
        if reasons:
            rejected.update(reasons)
        else:
            eligible.append(offer)
    eligible.sort(key=lambda q: (q["supplier_id"], q["quote_id"]))
    capacity_by_supplier = {}
    for offer in eligible:
        supplier_id = offer["supplier_id"]
        capacity_by_supplier[supplier_id] = max(capacity_by_supplier.get(supplier_id, 0), offer["confirmed_units"])
    max_on_time = sum(sorted(capacity_by_supplier.values(), reverse=True)[:2])
    result = {
        "scenario_id": scenario["scenario_id"], "po_id": scenario["po_id"], "currency": "INR",
        "units_to_source": demand, "offers_considered": len(offers), "eligible_offers": len(eligible),
        "eligible_suppliers": len(capacity_by_supplier), "rejection_counts": dict(sorted(rejected.items())),
        "maximum_on_time_units_up_to_two_suppliers": max_on_time,
    }
    best = cheapest_plan(eligible, demand)
    if best is None:
        return dict(result, plan_status="NO_ON_TIME_PLAN", allocations=[], landed_cost_paise=None,
                    full_arrival_date=None, unfilled_units=max(0, demand - max_on_time))
    rank, selected, quantities = best
    cost, arrival, count, _, _ = rank
    return dict(result, plan_status="SINGLE_SUPPLIER" if count == 1 else "TWO_SUPPLIER_SPLIT",
                allocations=allocate_rows(selected, quantities), landed_cost_paise=cost,
                full_arrival_date=arrival, unfilled_units=0)


def read_jsonl(path):
    with path.open(encoding="utf-8") as stream:
        return [json.loads(line) for line in stream if line.strip()]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=DATA)
    parser.add_argument("--po", required=True)
    options = parser.parse_args()
    scenario = next((row for row in read_jsonl(options.data / "scenarios.jsonl") if row["po_id"] == options.po), None)
    if scenario is None:
        parser.error(f"Unknown PO {options.po}")
    offers = [row for row in read_jsonl(options.data / "offers.jsonl") if row["scenario_id"] == scenario["scenario_id"]]
    print(json.dumps({"scenario": scenario, "recommended_plan": select_plan(scenario, offers)}, indent=2))
