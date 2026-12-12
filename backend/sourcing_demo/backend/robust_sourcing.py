"""Choose one sourcing commitment across a finite set of disruptions."""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from fractions import Fraction
from itertools import chain, combinations
from typing import Annotated, Literal

from pydantic import Field, model_validator

from .intake_models import IntakeModel, Money, NonBlank
from .mitigation import SourcingPool, money, offer_is_on_time

Score = Annotated[int, Field(strict=True, ge=0, le=100)]


class SupplierAssessment(IntakeModel):
    vendor_id: NonBlank
    company_relationship: Literal["established", "new", "unknown"] = "unknown"
    trust_score: Score | None = None
    reliability_score: Score | None = None
    source_reference: NonBlank


class SourcingPolicy(IntakeModel):
    approved_vendor_ids: list[NonBlank] | None = None
    supplier_assessments: list[SupplierAssessment] = Field(default_factory=list)
    min_trust_score: Score | None = None
    min_reliability_score: Score | None = None
    max_relationship_premium_inr: Money = Decimal("0.00")

    @model_validator(mode="after")
    def validate_unique_vendors(self):
        assessed = [row.vendor_id for row in self.supplier_assessments]
        for ids in (self.approved_vendor_ids, assessed):
            if ids is not None and len(set(ids)) != len(ids):
                raise ValueError("Vendor IDs cannot be repeated within a sourcing policy list.")
        return self


@dataclass(frozen=True)
class StressCase:
    name: str | None
    warehouse_units: int
    vendor_delays: dict[str, int]
    disabled_vendors: frozenset[str]


@dataclass(frozen=True)
class Offer:
    vendor_id: str
    arrival: str
    slack_days: int
    capacity: int
    price_paise: int
    freight_paise: int
    assessment: SupplierAssessment | None

    def on_time(self, case: StressCase) -> bool:
        return (self.vendor_id not in case.disabled_vendors
                and case.vendor_delays.get(self.vendor_id, 0) <= self.slack_days)

    def relationship_values(self) -> tuple[int, int, int]:
        if self.assessment is None:
            return (0, 0, 0)
        return (
            int(self.assessment.company_relationship == "established"),
            self.assessment.trust_score or 0,
            self.assessment.reliability_score or 0,
        )


@dataclass(frozen=True)
class OfferGroup:
    first: Offer | None
    second: Offer | None
    demands_by_availability: tuple[int, ...]

    def feasible_split(self, gap: int, baseline_floor: int, max_units: int) -> tuple[int, int, int] | None:
        # Every scenario needs a minimum from neither, one, or both on-time offers.
        # For a fixed total, the remaining constraints give an integer interval for the first offer.
        neither, first_only, second_only, both = self.demands_by_availability
        if neither > gap:
            return None
        first_min = max(int(self.first is not None), first_only - gap)
        second_min = max(int(self.second is not None), second_only - gap)
        total = max(first_min + second_min, both - gap, baseline_floor)
        first_capacity = self.first.capacity if self.first else 0
        second_capacity = self.second.capacity if self.second else 0
        low = max(first_min, total - second_capacity)
        high = min(first_capacity, total - second_min)
        return (total, low, high) if total <= max_units and low <= high else None

    def cost_line(self, total: int) -> tuple[int, int]:
        first_price = self.first.price_paise if self.first else 0
        second_price = self.second.price_paise if self.second else 0
        freight = sum(offer.freight_paise for offer in (self.first, self.second) if offer is not None)
        return freight + second_price * total, first_price - second_price

    def allocations(self, total: int, first_units: int) -> tuple[tuple[Offer, int], ...]:
        return tuple((offer, units) for offer, units in
                     ((self.first, first_units), (self.second, total - first_units)) if offer is not None)


def eligible_offers(pool: SourcingPool, policy: SourcingPolicy) -> tuple[list[Offer], dict[str, list[str]]]:
    assessments = {row.vendor_id: row for row in policy.supplier_assessments}
    allowed = None if policy.approved_vendor_ids is None else set(policy.approved_vendor_ids)
    excluded = {}
    offers = []
    deadline = date.fromisoformat(pool.deadline)
    for row in sorted(pool.offers, key=lambda offer: offer["vendor_id"]):
        if not offer_is_on_time(row, pool.deadline):
            continue
        vendor = row["vendor_id"]
        assessment = assessments.get(vendor)
        reasons = []
        if allowed is not None and vendor not in allowed:
            reasons.append("outside_approved_supplier_list")
        for criterion in ("trust_score", "reliability_score"):
            minimum = getattr(policy, f"min_{criterion}")
            if minimum is not None:
                value = getattr(assessment, criterion, None)
                if value is None or value < minimum:
                    reasons.append(f"{criterion}_below_minimum_or_unknown")
        if reasons:
            excluded[vendor] = reasons
            continue
        offers.append(Offer(
            vendor_id=vendor, arrival=row["arrival_date"],
            slack_days=(deadline - date.fromisoformat(row["arrival_date"])).days,
            capacity=row["available_units"], price_paise=int(Decimal(row["unit_price"]) * 100),
            freight_paise=int(Decimal(row["fixed_freight"]) * 100), assessment=assessment,
        ))
    return offers, excluded


def candidate_groups(offers, cases, demands):
    groups = chain(
        ((None, None),),
        ((offer, None) for offer in offers),
        ((a, b) for a, b in combinations(offers, 2) if a.vendor_id != b.vendor_id),
    )
    for first, second in groups:
        by_availability = [0, 0, 0, 0]
        for case, demand in zip(cases, demands, strict=True):
            mask = int(first is not None and first.on_time(case)) + 2 * int(second is not None and second.on_time(case))
            by_availability[mask] = max(by_availability[mask], demand)
        yield OfferGroup(first, second, tuple(by_availability))


def premium_endpoints(group, split, limit):
    total, low, high = split
    flat, slope = group.cost_line(total)
    if slope > 0:
        high = min(high, (limit - flat) // slope)
    elif slope < 0:
        low = max(low, -((limit - flat) // -slope))
    elif flat > limit:
        return
    if low <= high:
        yield group.allocations(total, low), flat + slope * low
        if high != low:
            yield group.allocations(total, high), flat + slope * high


def plan_rank(candidate):
    allocations, cost = candidate
    total = sum(units for _, units in allocations) or 1
    # The funded preference uses shares, so ordering more units cannot improve the score by itself.
    scores = tuple(
        -Fraction(sum(units * offer.relationship_values()[index] for offer, units in allocations), total)
        for index in range(3)
    )
    return (*scores, cost, len(allocations),
            tuple((offer.vendor_id, offer.arrival, units) for offer, units in allocations))


def available_capacity(offers, case):
    by_vendor = {}
    for offer in offers:
        if offer.on_time(case):
            by_vendor[offer.vendor_id] = max(by_vendor.get(offer.vendor_id, 0), offer.capacity)
    return sum(sorted(by_vendor.values(), reverse=True)[:2])


def recommend(pool: SourcingPool, scenarios: list[StressCase], policy: SourcingPolicy,
              baseline_backup_cost: str | None) -> dict:
    offers, excluded = eligible_offers(pool, policy)
    baseline = StressCase(None, pool.warehouse_units, {}, frozenset())
    cases = [baseline, *scenarios]
    demands = [pool.total_units - case.warehouse_units for case in cases]
    max_units = max(demands)
    # Require the best achievable baseline coverage before comparing worst cases.
    baseline_floor = min(demands[0], available_capacity(offers, baseline))
    groups = list(candidate_groups(offers, cases, demands))
    # A feasible gap remains feasible if the allowed shortfall increases.
    lower, upper = -1, max_units
    while upper - lower > 1:
        gap = (upper + lower) // 2
        if any(group.feasible_split(gap, baseline_floor, max_units) is not None for group in groups):
            upper = gap
        else:
            lower = gap

    feasible = [(group, split) for group in groups
                if (split := group.feasible_split(upper, baseline_floor, max_units)) is not None]
    least_cost = min(
        flat + min(slope * low, slope * high)
        for group, (total, low, high) in feasible
        for flat, slope in (group.cost_line(total),)
    )
    limit = least_cost + int(policy.max_relationship_premium_inr * 100)
    allocations, cost = min(
        (candidate for group, split in feasible for candidate in premium_endpoints(group, split, limit)),
        key=plan_rank,
    )
    coverage = []
    for case, demand in zip(cases, demands, strict=True):
        on_time = sum(units for offer, units in allocations if offer.on_time(case))
        capacity = available_capacity(offers, case)
        coverage.append({"minimum_original_supplier_units": max(0, demand - capacity),
                         "eligible_backup_capacity": capacity, "scenario_name": case.name, "warehouse_units": case.warehouse_units,
                         "on_time_supplier_units": on_time, "unfilled_units": max(0, demand - on_time),
                         "surplus_on_time_supplier_units": max(0, on_time - demand)})
    landed = Decimal(cost) / 100
    return {
        "currency": "INR",
        "order_commitment": [
            {"vendor_id": offer.vendor_id, "units": units, "baseline_arrival": offer.arrival,
             "landed_cost": money(Decimal(offer.price_paise * units + offer.freight_paise) / 100),
             "assessment": offer.assessment.model_dump() if offer.assessment else None}
            for offer, units in allocations
        ],
        "committed_landed_cost": money(landed),
        "premium_vs_baseline_backup_cost": (None if baseline_backup_cost is None
                                            else money(landed - Decimal(baseline_backup_cost))),
        "least_cost_for_same_worst_case_coverage": money(Decimal(least_cost) / 100),
        "relationship_premium": money(Decimal(cost - least_cost) / 100),
        "worst_case_unfilled_units": upper,
        "baseline_coverage": coverage[0],
        "scenario_coverage": coverage[1:],
        "excluded_vendors": excluded,
        "sourcing_policy": policy.model_dump(mode="json"),
    }
