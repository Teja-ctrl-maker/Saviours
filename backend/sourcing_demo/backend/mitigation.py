"""Resolve benchmark evidence and calculate deterministic mitigation reports."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from functools import lru_cache
import re

from pypdf import PdfReader

from .supplier_selection import cheapest_plan

CENT = Decimal("0.01")
THRESHOLD = Decimal("850000.00")
MIN_CONFIDENCE = Decimal("0.85")
CONTRACT_FILES = {
    "ALDER": "msa_alder.pdf",
    "BIRCH": "msa_birch.pdf",
    "CEDAR": "msa_cedar.pdf",
}
AUTHORITY = {"supplier": 1, "carrier": 2, "port_authority": 3}
CONFIDENCE = {"confirmed": Decimal("0.95"), "estimated": Decimal("0.85"), "unconfirmed": Decimal("0.82")}
ARRIVAL_PHRASES = {
    "Dispatch confirms revised arrival": "confirmed",
    "Dispatch currently estimates arrival": "estimated",
    "An unconfirmed arrival estimate is": "unconfirmed",
}
CONTRACT_HEADINGS = {
    "Agreement version and precedence": "agreement_applicability",
    "Currency and accounting": "currency", "Rupee denomination": "currency", "Currency and rounding": "currency",
    "Arrival and calendar days late": "arrival_and_late_days",
    "Grace and chargeable days": "excused_days_and_grace",
    "Percentage rate basis": "rate_and_basis", "Uncapped delivery damages": "rate_and_basis",
    "Per-order cap and rounding": "cap_and_rounding",
    "Qualifying event": "force_majeure_event", "Required evidence": "force_majeure_evidence",
    "Notice deadline": "force_majeure_notice_deadline", "Admitted days": "force_majeure_admitted_days",
}
POLICY_REFS = {
    "document": "docs/BENCHMARK_DECISION_RULES.md", "order_and_notice_matching": "SG-01",
    "supplier_plan": "SG-02", "total_exposure": "SG-03", "confidence_and_approval": "SG-04",
}
EVIDENCE_FIELDS = (
    "affected_pos", "contract_id", "extractions", "selected_notice_id", "conflict_alerts",
    "citations", "selected_notice_evidence", "contract_rule_trace", "decision_policy_refs",
)


@dataclass(frozen=True)
class SourcingPool:
    total_units: int
    warehouse_units: int
    deadline: str
    offers: tuple[dict, ...]


@dataclass(frozen=True)
class ResolvedIncident:
    orders: list[tuple[int, dict]]
    sourcing: SourcingPool
    arrival: date
    confidence: Decimal
    terms: dict
    relief_status: str
    relief_reason: str
    attributable_days: int
    evidence_fields: dict


def normalize(text):
    return " ".join(text.split())


def required(pattern, text):
    match = re.search(pattern, text, re.MULTILINE)
    if match is None:
        raise ValueError(f"Expected source text matching {pattern!r}.")
    return match


def parse_pdf_notice(pdf, expected_id, source_name):
    pages = [page.extract_text() for page in PdfReader(pdf).pages]
    source_page = next(
        (i for i, page in enumerate(pages, 1)
         if any(phrase in normalize(page) for phrase in ARRIVAL_PHRASES)),
        None,
    )
    return parse_notice("\n".join(pages), expected_id, source_name, source_page)


def parse_notice(combined, expected_id, source_name, source_page=None):
    text = normalize(combined)
    found_id = required(r"Notice reference: (\S+)", text)[1]
    if found_id != expected_id:
        raise ValueError("Notice ID differs from its submitted reference.")
    issuer = required(r"Issuer type: (port authority|carrier|supplier)", text)[1].replace(" ", "_")
    if issuer == "port_authority":
        place = required(r"Traffic through (.+?) on the (.+?) route is affected by ([^.]+)\.", text)
        site, route, cause = place.groups()
    elif issuer == "carrier":
        route = required(r"^(?:Subject: )?Operations update for ([^\n]+)", combined)[1].strip()
        site, cause = required(r"Dispatch has flagged shipments for (.+?) after ([^.]+)\.", text).groups()
    else:
        route, site, cause = required(r"Our consignments via the (.+?) lane and (.+?) are affected by ([^.]+)\.", text).groups()
    arrival = required(
        r"(" + "|".join(ARRIVAL_PHRASES) + r") (\d{4}-\d{2}-\d{2}) for incoming ([^.]+)\.", text
    )
    claim = re.search(
        r"Force majeure claim received (\d{4}-\d{2}-\d{2})\. Written records attribute (\d+) calendar day\(s\) of the transport interruption to this event\.",
        text,
    )
    facts = {
        "notice_id": found_id, "source_type": issuer, "published_at_utc": required(r"Issued \(UTC\): ([\dT:\-]+Z)", text)[1],
        "site": site, "route": route, "item": arrival[3], "cause": cause.replace(" ", "_"),
        "onset_date": required(r"Disruption onset: (\d{4}-\d{2}-\d{2})", text)[1],
        "revised_arrival": arrival[2], "signal_strength": ARRIVAL_PHRASES[arrival[1]],
    }
    evidence = {
        "notice_id": found_id, "path": source_name, "page": source_page, "revised_arrival_quote": arrival[0],
        "claim_quote": claim[0] if claim else None, "claim_received_date": claim[1] if claim else None,
        "documented_attributable_days": int(claim[2]) if claim else None,
    }
    return facts, evidence


def choose_notice(notices):
    facts, evidence = max(notices, key=lambda n: (AUTHORITY[n[0]["source_type"]], n[0]["published_at_utc"]))
    conflicts = []
    for other, _ in notices:
        if (other["site"], other["route"], other["item"], other["onset_date"]) != (
            facts["site"], facts["route"], facts["item"], facts["onset_date"]
        ):
            raise ValueError("Source notices describe different incidents.")
        if other["revised_arrival"] != facts["revised_arrival"]:
            conflicts.append({
                "field": "revised_arrival", "selected_notice_id": facts["notice_id"],
                "selected_value": facts["revised_arrival"], "other_notice_id": other["notice_id"],
                "other_value": other["revised_arrival"], "resolution": (
                    "latest_with_equal_authority" if other["source_type"] == facts["source_type"] else "source_authority"
                ),
            })
    return facts, evidence, conflicts


@lru_cache
def read_contract(path):
    citations, by_role, rules = [], defaultdict(list), defaultdict(list)
    for page, pdf_page in enumerate(PdfReader(path).pages, 1):
        text = pdf_page.extract_text()
        headings = list(re.finditer(r"(?m)^(\d+(?:\.\d+)+) ([^\n]+)\n", text))
        for offset, heading in enumerate(headings):
            if heading[2] not in CONTRACT_HEADINGS:
                continue
            end = headings[offset + 1].start() if offset + 1 < len(headings) else len(text)
            role = CONTRACT_HEADINGS[heading[2]]
            snippet = normalize(text[heading.end():end])
            citations.append({"doc_name": path.name, "page": page, "section": heading[1], "quote": snippet})
            by_role[role].append(snippet)
            rules[role].append(heading[1])
    if set(rules) != set(CONTRACT_HEADINGS.values()):
        raise ValueError(f"Missing operative clauses in {path.name}.")
    scope = by_role["agreement_applicability"][0]
    version, start, end = required(
        r"version (\d+(?:\.\d+)+)\. Use this version for orders accepted from (\d{4}-\d{2}-\d{2}) through (\d{4}-\d{2}-\d{2})",
        scope,
    ).groups()
    return citations, dict(by_role), {
        "agreement_id": required(r"purchase order must state MSA ([A-Z]+),", scope)[1],
        "version": version, "doc_name": path.name, "effective_from": start, "effective_through": end, "rules": dict(rules),
    }


def round_money(number):
    return number.quantize(CENT, rounding=ROUND_HALF_UP)


def money(number):
    return format(round_money(Decimal(number)), "f")


def majeure(facts, evidence, clauses):
    days = evidence["documented_attributable_days"]
    if days is None:
        return "not_claimed", "no_claim", 0
    event_rule = clauses["force_majeure_event"][0].split(".")[0].lower()
    if facts["cause"].replace("_", " ") not in event_rule:
        return "denied", "event_excluded", 0
    proof = required(
        r"written record from (?:a|the) (port authority(?: or carrier)?) identifying", clauses["force_majeure_evidence"][0]
    )[1]
    allowed = {issuer.strip().replace(" ", "_") for issuer in proof.split(" or ")}
    if facts["source_type"] not in allowed:
        return "denied", "evidence_source_ineligible", 0
    notice_window = int(required(r"0 through (\d+), inclusive", clauses["force_majeure_notice_deadline"][0])[1])
    elapsed = (date.fromisoformat(evidence["claim_received_date"]) - date.fromisoformat(facts["onset_date"])).days
    if not 0 <= elapsed <= notice_window:
        return "denied", "notice_late", 0
    return "granted", "conditions_met", days


def calculate_penalty(po, row_number, arrival, attributable_days, terms):
    gross_days = max(0, (date.fromisoformat(arrival) - date.fromisoformat(po["promised_arrival"])).days)
    excused = min(gross_days, attributable_days)
    grace = int(required(r"subtract (\d+) calendar days? of grace", terms["excused_days_and_grace"][0])[1])
    chargeable = max(0, gross_days - excused - grace)
    rate_text = terms["rate_and_basis"][-1]
    cap_text = terms["cap_and_rounding"][0]
    if "percent" in rate_text:
        rate = Decimal(required(r"(\d+(?:\.\d+)?) percent", rate_text)[1]) / 100
        cap_fraction = Decimal(required(r"(\d+(?:\.\d+)?) percent", cap_text)[1]) / 100
        value = Decimal(po["order_value"])
        uncapped = chargeable * rate * value
        cap = cap_fraction * value
        pieces = {"type": "percentage_daily", "daily_rate_fraction": str(rate), "purchase_order_value": money(value),
                  "cap_fraction_of_order_value": str(cap_fraction)}
    else:
        cap = Decimal(required(r"cap is INR (\d+(?:\.\d+)?)", cap_text)[1]).quantize(CENT)
        if "first" in rate_text:
            first_rate, tier_days, next_rate = required(
                r"INR (\d+) for each of the first (\d+) chargeable days and INR (\d+)", rate_text
            ).groups()
            first = min(chargeable, int(tier_days))
            later = chargeable - first
            uncapped = round_money(first * Decimal(first_rate) + later * Decimal(next_rate))
            pieces = {"type": "marginal_daily_tiers", "first_tier_days": first, "later_tier_days": later,
                      "first_tier_rate": money(first_rate), "later_tier_rate": money(next_rate)}
        else:
            rate = round_money(Decimal(required(r"INR (\d+(?:\.\d+)?) multiplied", rate_text)[1]))
            uncapped = chargeable * rate
            pieces = {"type": "fixed_daily", "daily_rate": money(rate)}
    return {
        "po_id": po["po_id"], "late_calendar_days": gross_days, "excused_days": excused, "grace_days": grace,
        "chargeable_days": chargeable, "penalty": money(min(uncapped, cap)),
        "calculation": dict(pieces, uncapped_amount=format(uncapped, "f"), cap_amount=format(cap, "f"),
                            cap_applied=uncapped > cap, rounding="half_up_to_INR_0.01"),
        "purchase_order_evidence": {
            "path": "request.json", "row_pointer": f"/purchase_orders/{row_number}",
            "fields": ["msa_id", "msa_version", "accepted_on", "promised_arrival", "order_value", "currency"],
        },
    }


def sourcing_pool(affected, erp):
    distinct_keys = {(po["item_id"], po["destination_id"], po["currency"], po["backup_deadline"]) for _, po in affected}
    if len(distinct_keys) != 1:
        raise ValueError("The affected orders must share a material, destination, currency, and backup deadline.")
    item, destination, currency, deadline = distinct_keys.pop()
    if currency != "INR":
        raise ValueError("The benchmark agreements and sourcing model require INR.")
    total = sum(po["quantity"] for _, po in affected)
    warehouse = min(total, sum(row["units"] for row in erp["warehouse_stock"]
                               if (row["item_id"], row["destination_id"]) == (item, destination)))
    offers = tuple(
        offer for offer in erp["vendor_offers"]
        if (offer["item_id"], offer["destination_id"], offer["currency"]) == (item, destination, currency)
    )
    return SourcingPool(total, warehouse, deadline, offers)


def smallest_landed_cost(pool):
    demand = pool.total_units - pool.warehouse_units
    plan = {"type": "warehouse", "warehouse_units": pool.warehouse_units, "vendor_units_required": demand,
            "deadline": pool.deadline, "unfilled_units": 0, "allocations": []}
    if demand == 0:
        return plan, Decimal(0)
    eligible = sorted((
        {"supplier_id": offer["vendor_id"], "quote_id": offer["vendor_id"], "confirmed_units": offer["available_units"],
         "promised_arrival": offer["arrival_date"], "unit_price_paise": int(Decimal(offer["unit_price"]) * 100),
         "fixed_freight_paise": int(Decimal(offer["fixed_freight"]) * 100)}
        for offer in pool.offers
        if offer_is_on_time(offer, pool.deadline)
    ), key=lambda offer: offer["supplier_id"])
    best = cheapest_plan(eligible, demand)
    if best is None:
        stock_by_vendor = defaultdict(int)
        for offer in eligible:
            vendor = offer["supplier_id"]
            stock_by_vendor[vendor] = max(stock_by_vendor[vendor], offer["confirmed_units"])
        missing = demand - sum(sorted(stock_by_vendor.values(), reverse=True)[:2])
        return dict(plan, type="none", unfilled_units=missing), None
    rank, selected, quantities = best
    for offer, units in zip(selected, quantities, strict=True):
        landed = Decimal(offer["unit_price_paise"] * units + offer["fixed_freight_paise"]) / 100
        plan["allocations"].append({"vendor_id": offer["supplier_id"], "units": units,
                                    "arrival_date": offer["promised_arrival"], "cost": money(landed)})
    return dict(plan, type="single" if len(selected) == 1 else "split"), Decimal(rank[0]) / 100


def offer_is_on_time(offer, deadline):
    return offer["arrival_date"] <= deadline and offer["available_units"] > 0


def resolve_incident(notices, purchase_orders, erp, contracts_dir):
    chosen, evidence, conflicts = choose_notice(notices)
    orders = [
        (position, po) for position, po in enumerate(purchase_orders)
        if po["status"] == "OPEN" and (po["site"], po["route"], po["item_description"])
        == (chosen["site"], chosen["route"], chosen["item"])
    ]
    if not orders:
        raise ValueError("No matching open purchase orders.")
    linked_contracts = {(po["msa_id"], po["msa_version"]) for _, po in orders}
    if len(linked_contracts) != 1:
        raise ValueError("The affected orders must share one contract and version.")
    contract, version = linked_contracts.pop()
    if contract not in CONTRACT_FILES:
        raise ValueError("The affected orders reference an unsupported contract.")
    citations, terms, trace = read_contract(contracts_dir / CONTRACT_FILES[contract])
    if (trace["agreement_id"], trace["version"]) != (contract, version):
        raise ValueError("No governing contract with the stated agreement ID and version was found.")
    if any(not trace["effective_from"] <= po["accepted_on"] <= trace["effective_through"] for _, po in orders):
        raise ValueError("The governing contract was outside its effective dates for an affected order.")
    if "Indian rupees (INR)" not in terms["currency"][0]:
        raise ValueError("The governing contract does not specify INR.")
    relief_status, reason, relief_days = majeure(chosen, evidence, terms)
    return ResolvedIncident(
        orders=orders,
        sourcing=sourcing_pool(orders, erp),
        arrival=date.fromisoformat(chosen["revised_arrival"]),
        confidence=CONFIDENCE[chosen["signal_strength"]] - (Decimal("0.06") if conflicts else 0),
        terms=terms,
        relief_status=relief_status,
        relief_reason=reason,
        attributable_days=relief_days,
        evidence_fields={
            "affected_pos": sorted(po["po_id"] for _, po in orders),
            "contract_id": contract, "extractions": [facts for facts, _ in notices],
            "selected_notice_id": chosen["notice_id"], "conflict_alerts": conflicts, "citations": citations,
            "selected_notice_evidence": evidence, "contract_rule_trace": trace, "decision_policy_refs": POLICY_REFS,
        },
    )


def restore_incident(report, purchase_orders, erp):
    """Rebuild calculation inputs from an immutable workflow report and its ERP snapshot."""
    evidence = report["selected_notice_evidence"]
    chosen = next(facts for facts in report["extractions"] if facts["notice_id"] == report["selected_notice_id"])
    included = set(report["affected_pos"])
    orders = [(row, po) for row, po in enumerate(purchase_orders) if po["po_id"] in included]
    if not orders or {po["po_id"] for _, po in orders} != included:
        raise ValueError("The saved ERP snapshot is missing an affected purchase order.")
    quotes = {citation["section"]: citation["quote"] for citation in report["citations"]}
    terms = {role: [quotes[section] for section in sections]
             for role, sections in report["contract_rule_trace"]["rules"].items()}
    relief = report["force_majeure"]
    return ResolvedIncident(
        orders=orders,
        sourcing=sourcing_pool(orders, erp),
        arrival=date.fromisoformat(chosen["revised_arrival"]),
        confidence=Decimal(report["confidence_score"]),
        terms=terms,
        relief_status=relief["decision"],
        relief_reason=relief["reason"],
        attributable_days=evidence["documented_attributable_days"] if relief["decision"] == "granted" else 0,
        evidence_fields={field: report[field] for field in EVIDENCE_FIELDS},
    )


def financial_breakdown(base: Decimal, backup: Decimal | None) -> dict:
    known_exposure = base if backup is None else base + backup
    return {
        "currency": "INR",
        "base_penalty": money(base),
        "backup_cost": None if backup is None else money(backup),
        "total_exposure": money(known_exposure),
        "exposure_is_lower_bound": backup is None,
    }


def evaluate_incident(incident, arrival, pool):
    calculations = [
        calculate_penalty(po, row, arrival.isoformat(), incident.attributable_days, incident.terms)
        for row, po in incident.orders
    ]
    excused_by_po = {row["po_id"]: row["excused_days"] for row in calculations}
    unique_excused_days = set(excused_by_po.values())
    excused_days = unique_excused_days.pop() if len(unique_excused_days) == 1 else excused_by_po
    plan, backup = smallest_landed_cost(pool)
    base = sum(Decimal(calculation["penalty"]) for calculation in calculations)
    totals = financial_breakdown(base, backup)
    exposure = Decimal(totals["total_exposure"])
    reasons = [
        name for name, condition in (("exposure_above_threshold", exposure > THRESHOLD),
                                      ("confidence_below_threshold", incident.confidence < MIN_CONFIDENCE)) if condition
    ]
    return {
        **incident.evidence_fields,
        "force_majeure": {"decision": incident.relief_status, "reason": incident.relief_reason,
                          "excused_days_per_po": excused_days},
        "penalty_by_po": calculations, "recommended_plan": plan,
        "financial_breakdown": totals,
        "approval": {"status": "PAUSED_HITL_REQUIRED" if reasons else "COMPLETED",
                     "confidence_score": str(incident.confidence), "threshold": money(THRESHOLD), "reasons": reasons},
    }
