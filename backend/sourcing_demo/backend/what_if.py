"""Evaluate independent hypothetical changes to a saved incident."""

from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal
from typing import Annotated
from uuid import UUID

from pydantic import Field, StrictBool, model_validator

from . import mitigation, robust_sourcing
from .intake_models import IntakeModel, NonBlank, Units

REFERENCE_FIELD = "_what_if_reference"


class SupplierChange(IntakeModel):
    vendor_id: NonBlank
    extra_days: Units = 0
    disabled: StrictBool = False


class Scenario(IntakeModel):
    name: NonBlank
    incumbent_extra_days: Units = 0
    warehouse_units_reduction: Units = 0
    suppliers: list[SupplierChange] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_unique_suppliers(self):
        if len({change.vendor_id for change in self.suppliers}) != len(self.suppliers):
            raise ValueError("Each vendor may appear only once in a scenario.")
        return self


class WhatIfRequest(IntakeModel):
    scenarios: Annotated[list[Scenario], Field(min_length=1, max_length=10)]
    sourcing_policy: robust_sourcing.SourcingPolicy = Field(default_factory=robust_sourcing.SourcingPolicy)

    @model_validator(mode="after")
    def validate_unique_scenarios(self):
        if len({scenario.name for scenario in self.scenarios}) != len(self.scenarios):
            raise ValueError("Scenario names must be unique.")
        return self


class ScenarioDelta(IntakeModel):
    base_penalty: str
    backup_cost: str | None
    total_exposure: str | None
    unfilled_units: int


class ScenarioResult(IntakeModel):
    assumptions: Scenario
    report: dict
    delta_from_baseline: ScenarioDelta
    explanations: list[str]


class WhatIfResponse(IntakeModel):
    incident_id: UUID
    revision: int
    baseline: dict
    scenarios: list[ScenarioResult]
    robust_recommendation: dict


class ScenarioInputError(ValueError):
    """A hypothetical change cannot be applied to this incident."""


def add_days(day, extra_days):
    try:
        return day + timedelta(days=extra_days)
    except OverflowError as error:
        raise ScenarioInputError("A delay would move an arrival outside the supported calendar.") from error


def apply_scenario(pool, scenario):
    if scenario.warehouse_units_reduction > pool.warehouse_units:
        raise ScenarioInputError(
            f"Requested warehouse reduction exceeds the {pool.warehouse_units} usable units."
        )
    changes = {change.vendor_id: change for change in scenario.suppliers}
    matching_ids = {offer["vendor_id"] for offer in pool.offers}
    unknown_ids = sorted(changes.keys() - matching_ids)
    if unknown_ids:
        raise ScenarioInputError(f"No matching ERP offers for vendor IDs {', '.join(unknown_ids)}.")

    offers = []
    for offer in pool.offers:
        change = changes.get(offer["vendor_id"])
        if change is None:
            offers.append(offer)
        elif not change.disabled:
            arrival = add_days(date.fromisoformat(offer["arrival_date"]), change.extra_days)
            offers.append({**offer, "arrival_date": arrival.isoformat()})
    return replace(pool, warehouse_units=pool.warehouse_units - scenario.warehouse_units_reduction,
                   offers=tuple(offers))


def scenario_report(incident, arrival, pool):
    report = mitigation.evaluate_incident(incident, arrival, pool)
    allocations = report["recommended_plan"]["allocations"]
    totals = report["financial_breakdown"]
    approval = report["approval"]
    above_threshold = "exposure_above_threshold" in approval["reasons"]
    approval["exposure_above_threshold"] = (
        None if totals["exposure_is_lower_bound"] and not above_threshold else above_threshold
    )
    approval["confidence_below_threshold"] = "confidence_below_threshold" in approval["reasons"]
    return {
        **report,
        "incumbent_arrival": arrival.isoformat(),
        "latest_backup_arrival": max((row["arrival_date"] for row in allocations), default=None),
    }


def report_delta(baseline, report):
    before = baseline["financial_breakdown"]
    after = report["financial_breakdown"]
    both_exact = not (before["exposure_is_lower_bound"] or after["exposure_is_lower_bound"])
    return ScenarioDelta(
        base_penalty=mitigation.money(Decimal(after["base_penalty"]) - Decimal(before["base_penalty"])),
        backup_cost=(mitigation.money(Decimal(after["backup_cost"]) - Decimal(before["backup_cost"]))
                     if both_exact else None),
        total_exposure=(mitigation.money(Decimal(after["total_exposure"]) - Decimal(before["total_exposure"]))
                        if both_exact else None),
        unfilled_units=report["recommended_plan"]["unfilled_units"] - baseline["recommended_plan"]["unfilled_units"],
    )


def explain(baseline, report, original_pool, scenario_pool, scenario, delta):
    before = baseline["recommended_plan"]
    after = report["recommended_plan"]
    explanations = []
    if scenario.incumbent_extra_days:
        explanations.append(
            f"The incumbent arrival moves to {report['incumbent_arrival']}. "
            f"The resulting contract penalty is INR {report['financial_breakdown']['base_penalty']} "
            f"(change INR {delta.base_penalty})."
        )
    if scenario.warehouse_units_reduction:
        explanations.append(
            f"Usable warehouse stock falls from {before['warehouse_units']} to {after['warehouse_units']} units."
        )
    previously_on_time = {offer["vendor_id"] for offer in original_pool.offers
                          if mitigation.offer_is_on_time(offer, original_pool.deadline)}
    still_on_time = {offer["vendor_id"] for offer in scenario_pool.offers
                     if mitigation.offer_is_on_time(offer, scenario_pool.deadline)}
    for change in scenario.suppliers:
        if change.disabled:
            explanations.append(f"Supplier {change.vendor_id} is unavailable in this scenario.")
        elif change.extra_days:
            impact = (" and misses the backup deadline"
                      if change.vendor_id in previously_on_time - still_on_time else "")
            explanations.append(f"Supplier {change.vendor_id} is delayed by {change.extra_days} days{impact}.")

    if after["unfilled_units"]:
        explanations.append(f"The best available on-time capacity leaves {after['unfilled_units']} units uncovered.")
    elif explanations:
        if after["allocations"]:
            allocations = ", ".join(f"{row['vendor_id']} ({row['units']} units)" for row in after["allocations"])
            line = f"The lowest-cost on-time plan sources from {allocations}."
            if delta.backup_cost is not None:
                line += f" Backup cost changes by INR {delta.backup_cost}."
            explanations.append(line)
        else:
            explanations.append("Warehouse stock covers the entire demand.")
    else:
        explanations.append("The scenario uses the same inputs as the baseline.")
    return explanations


def compare(incident_id: UUID, revision: int, saved: dict, request: WhatIfRequest) -> WhatIfResponse:
    reference = saved[REFERENCE_FIELD]
    incident = mitigation.restore_incident(saved, reference["purchase_orders"], reference["erp_snapshot"])
    policy = request.sourcing_policy
    policy_vendors = set(policy.approved_vendor_ids or ()) | {row.vendor_id for row in policy.supplier_assessments}
    unknown_vendors = sorted(policy_vendors - {offer["vendor_id"] for offer in incident.sourcing.offers})
    if unknown_vendors:
        raise ScenarioInputError(f"No matching ERP offers for sourcing policy vendor IDs {', '.join(unknown_vendors)}.")
    eligible, _ = robust_sourcing.eligible_offers(incident.sourcing, policy)
    eligible_ids = {offer.vendor_id for offer in eligible}

    def eligible_pool(pool):
        return replace(pool, offers=tuple(offer for offer in pool.offers if offer["vendor_id"] in eligible_ids))

    baseline_pool = eligible_pool(incident.sourcing)
    baseline = scenario_report(incident, incident.arrival, baseline_pool)
    results = []
    stress_cases = []
    for scenario in request.scenarios:
        try:
            pool = apply_scenario(incident.sourcing, scenario)
            arrival = add_days(incident.arrival, scenario.incumbent_extra_days)
        except ScenarioInputError as error:
            raise ScenarioInputError(f"Scenario {scenario.name!r}: {error}") from error
        scenario_pool = eligible_pool(pool)
        report = scenario_report(incident, arrival, scenario_pool)
        delta = report_delta(baseline, report)
        stress_cases.append(robust_sourcing.StressCase(
            name=scenario.name,
            warehouse_units=pool.warehouse_units,
            vendor_delays={change.vendor_id: change.extra_days for change in scenario.suppliers},
            disabled_vendors=frozenset(change.vendor_id for change in scenario.suppliers if change.disabled),
        ))
        results.append(ScenarioResult(
            assumptions=scenario,
            report=report,
            delta_from_baseline=delta,
            explanations=explain(baseline, report, baseline_pool, scenario_pool, scenario, delta),
        ))
    recommendation = robust_sourcing.recommend(
        incident.sourcing, stress_cases, policy, baseline["financial_breakdown"]["backup_cost"],
    )
    commitment_cost = Decimal(recommendation["committed_landed_cost"])
    coverage_rows = [recommendation["baseline_coverage"], *recommendation["scenario_coverage"]]
    reports = [baseline, *(result.report for result in results)]
    for coverage, report in zip(coverage_rows, reports, strict=True):
        # A priced partial commitment does not establish the cost of complete coverage.
        backup = commitment_cost if coverage["unfilled_units"] == 0 else None
        penalty = Decimal(report["financial_breakdown"]["base_penalty"])
        coverage["financial_breakdown"] = mitigation.financial_breakdown(penalty, backup)
    return WhatIfResponse(
        incident_id=incident_id, revision=revision, baseline=baseline, scenarios=results,
        robust_recommendation=recommendation,
    )
