const byId = (id) => document.getElementById(id);
const form = byId("scenario-form");
const incumbentDelayInput = byId("incumbent-delay");
const delayInput = byId("delay");
const budgetInput = byId("budget");
const approveTrusted = byId("approve-trusted");
const supplierOptions = byId("supplier-options");
const statusLine = byId("status");
const money = new Intl.NumberFormat("en-IN", {
  style: "currency", currency: "INR", minimumFractionDigits: 0, maximumFractionDigits: 2,
});
const dayFormat = new Intl.DateTimeFormat("en-IN", {
  day: "numeric", month: "short", year: "numeric", timeZone: "UTC",
});

let fixture;
let incidentId;
let incumbentArrival;
let timer;
let currentRequest;
let reviewedScenario;
const queueButton = byId("queue-recovery");
byId("recovery-form").addEventListener("submit", async event => {
  event.preventDefault();
  if (!reviewedScenario) return;
  const snapshot = reviewedScenario;
  const cutoff = byId("confirmation-cutoff").value;
  const stillCurrent = () => snapshot === reviewedScenario && byId("confirmation-cutoff").value === cutoff;
  queueButton.disabled = true;
  const key = byId("recovery-key");
  try {
    const reply = await request("api/v1/incidents/" + incidentId + "/recovery-reply", {
      ...snapshot, confirmation_cutoff: cutoff + ":00+05:30",
    }, {headers: {"X-API-Key": key.value}});
    if (stillCurrent()) byId("recovery-status").textContent = reply.status === "approved"
      ? "This reply was already approved." : "Full sample reply ready to review in Approvals.";
    key.value = "";
  } catch (error) {
    if (stillCurrent()) byId("recovery-status").textContent = error.message;
  } finally {
    queueButton.disabled = !reviewedScenario;
  }
});
byId("confirmation-cutoff").addEventListener("input", () => { byId("recovery-status").textContent = ""; });

function message(text, error = false) {
  statusLine.textContent = text;
  statusLine.dataset.error = String(error);
}

async function request(path, body, options = {}) {
  const headers = body === undefined ? options.headers : {
    "Content-Type": "application/json", ...options.headers,
  };
  const response = await fetch(path, {
    method: body === undefined ? "GET" : "POST",
    body: body === undefined ? undefined : JSON.stringify(body),
    ...options,
    headers,
  });
  if (!response.ok) {
    const data = await response.json().catch(() => ({}));
    const detail = typeof data.detail === "string" ? data.detail : data.detail?.message;
    throw new Error(detail ?? `API request failed (HTTP ${response.status}).`);
  }
  return response.json();
}

function dateFromIso(date) {
  return new Date(`${date}T00:00:00Z`);
}

function textElement(tag, text) {
  const element = document.createElement(tag);
  element.textContent = text;
  return element;
}

function renderSupplierInputs() {
  supplierOptions.replaceChildren();
  for (const supplier of fixture.sourcing_policy.supplier_assessments) {
    if (supplier.vendor_id === fixture.trusted_vendor_id) continue;
    const offer = fixture.intake.erp_snapshot.vendor_offers.find((row) => row.vendor_id === supplier.vendor_id);
    const label = document.createElement("label");
    label.className = "supplier-option";
    const checkbox = document.createElement("input");
    checkbox.type = "checkbox";
    checkbox.value = supplier.vendor_id;
    checkbox.checked = fixture.sourcing_policy.approved_vendor_ids.includes(supplier.vendor_id);
    const detail = document.createElement("span");
    const heading = `Supplier ${supplier.vendor_id} · ${supplier.company_relationship}`;
    const evidence = `Trust ${supplier.trust_score} · reliability ${supplier.reliability_score} · `
      + `${offer.available_units} units at ${money.format(offer.unit_price)}/unit`;
    detail.append(textElement("strong", heading), textElement("small", evidence));
    label.append(checkbox, detail);
    supplierOptions.append(label);
  }
}

function restoreDefaults() {
  incumbentDelayInput.value = 0;
  delayInput.value = fixture.default_delay_days;
  budgetInput.value = fixture.sourcing_policy.max_relationship_premium_inr;
  approveTrusted.checked = fixture.sourcing_policy.approved_vendor_ids.includes(fixture.trusted_vendor_id);
  renderSupplierInputs();
}

function updateArrivals() {
  const originalLine = byId("incumbent-arrival");
  if (incumbentDelayInput.validity.valid) {
    const projected = dateFromIso(incumbentArrival);
    projected.setUTCDate(projected.getUTCDate() + incumbentDelayInput.valueAsNumber);
    originalLine.textContent = `Forecast ${dayFormat.format(projected)}`;
  } else {
    originalLine.textContent = "Enter a whole number from 0 to 365.";
  }
  const days = delayInput.valueAsNumber;
  const line = byId("arrival");
  if (!delayInput.validity.valid) {
    line.textContent = "Enter a whole number from 0 to 365.";
    return;
  }
  const offer = fixture.intake.erp_snapshot.vendor_offers.find((row) => row.vendor_id === fixture.trusted_vendor_id);
  const arrival = dateFromIso(offer.arrival_date);
  arrival.setUTCDate(arrival.getUTCDate() + days);
  const timing = arrival > dateFromIso(fixture.deadline) ? "past the deadline" : "on time";
  line.textContent = `A would arrive on ${dayFormat.format(arrival)} · ${timing}`;
}

function renderModelCalculation(plan, report) {
  const scenario = plan.scenario_coverage[0];
  byId("model-coverage").textContent =
    `Scenario shortage = max(0, ${fixture.quantity} demand − ${scenario.warehouse_units} warehouse − `
    + `${scenario.on_time_supplier_units} on time) = ${scenario.unfilled_units} units. `
    + `Worst-case shortage = max(${plan.baseline_coverage.unfilled_units} baseline, ${scenario.unfilled_units} scenario) `
    + `= ${plan.worst_case_unfilled_units} units.`;
  byId("model-cost").textContent =
    `${money.format(plan.least_cost_for_same_worst_case_coverage)} lowest cost at this coverage + `
    + `${money.format(plan.relationship_premium)} relationship premium = ${money.format(plan.committed_landed_cost)}. `
    + "Approved suppliers must meet the evidence thresholds. The premium can favor established relationships, then trust, then reliability.";

  const penalty = report.penalty_by_po[0];
  const calculation = penalty.calculation;
  byId("model-penalty").textContent =
    `${penalty.late_calendar_days} late days − ${penalty.excused_days} excused days − ${penalty.grace_days} grace days `
    + `gives ${penalty.chargeable_days} chargeable days. `
    + `min(${calculation.first_tier_days} × ${money.format(calculation.first_tier_rate)} + `
    + `${calculation.later_tier_days} × ${money.format(calculation.later_tier_rate)}, `
    + `${money.format(calculation.cap_amount)} cap) = ${money.format(penalty.penalty)}.`;
  const rules = report.contract_rule_trace.rules;
  const sections = new Set([...rules.excused_days_and_grace, ...rules.rate_and_basis, ...rules.cap_and_rounding]);
  const citations = report.citations.filter((citation) => sections.has(citation.section));
  byId("model-clauses").textContent =
    `${report.contract_id} ${report.contract_rule_trace.version} · `
    + citations.map((citation) => `§${citation.section} (p. ${citation.page})`).join(", ");
  const totals = scenario.financial_breakdown;
  byId("model-exposure").textContent = totals.exposure_is_lower_bound
    ? `At least ${money.format(totals.total_exposure)} in contract penalties. The current commitment leaves units uncovered, so the cost of full recovery is unknown.`
    : `${money.format(totals.base_penalty)} penalty + ${money.format(totals.backup_cost)} approved backup cost = ${money.format(totals.total_exposure)}.`;
}

function renderResult(analysis) {
  const plan = analysis.robust_recommendation;
  const scenario = plan.scenario_coverage[0];
  const report = analysis.scenarios[0].report;
  const totals = scenario.financial_breakdown;
  const onTime = scenario.on_time_supplier_units;
  const shortfall = plan.worst_case_unfilled_units;
  const lateUnits = plan.order_commitment.reduce((committed, row) => committed + row.units, 0) - onTime;
  const difference = Number(plan.premium_vs_baseline_backup_cost);
  byId("penalty").textContent = money.format(totals.base_penalty);
  const chargeableDays = report.penalty_by_po[0].chargeable_days;
  byId("penalty-days").textContent = `${chargeableDays} chargeable day${chargeableDays === 1 ? "" : "s"}`;
  byId("cost").textContent = money.format(plan.committed_landed_cost);
  byId("cost-change").textContent = difference === 0 ? "Matches initial backup cost"
    : `${money.format(Math.abs(difference))} ${difference > 0 ? "above" : "below"} initial backup cost`;
  byId("exposure").textContent = `${totals.exposure_is_lower_bound ? "≥" : ""}${money.format(totals.total_exposure)}`;
  byId("exposure-note").textContent = totals.exposure_is_lower_bound
    ? "Lower bound · full recovery unpriced" : "Penalty + approved backup cost";
  byId("exposure-card").dataset.shortage = String(totals.exposure_is_lower_bound);
  byId("on-time").textContent = `${onTime} units`;
  byId("coverage").textContent = `of ${fixture.quantity} needed`;
  byId("shortfall").textContent = `${shortfall} units`;
  byId("shortfall-card").dataset.shortage = String(shortfall > 0);

  const allocations = byId("allocations");
  allocations.replaceChildren();
  for (const row of plan.order_commitment) {
    const entry = document.createElement("tr");
    const onTimeForVendor = row.vendor_id === fixture.trusted_vendor_id ? row.units - lateUnits : row.units;
    entry.append(textElement("td", `Supplier ${row.vendor_id}`), textElement("td", row.units),
      textElement("td", onTimeForVendor),
      textElement("td", money.format(row.landed_cost)));
    allocations.append(entry);
  }
  if (plan.order_commitment.length === 0) {
    const entry = document.createElement("tr");
    const cell = textElement("td", "No supplier commitment available");
    cell.colSpan = 4;
    entry.append(cell);
    allocations.append(entry);
  }

  let reason = shortfall > 0
    ? `The selected suppliers can leave ${shortfall} units uncovered in the worst case under this policy.`
    : "This commitment covers demand in both the baseline and the simulated delay.";
  if (lateUnits > 0) {
    reason += ` Committed cost includes ${lateUnits} units from A that are on time in the baseline and late in this scenario.`;
  }
  if (Number(plan.relationship_premium) > 0) {
    reason += ` It spends ${money.format(plan.relationship_premium)} more on established relationships or stronger scorecards than the cheapest commitment with the same coverage (${money.format(plan.least_cost_for_same_worst_case_coverage)}).`;
  } else {
    reason += " The plan uses no relationship premium.";
  }
  byId("priority").textContent = reason;

  const exclusionLabels = {
    outside_approved_supplier_list: "outside the approved list",
    trust_score_below_minimum_or_unknown: "below the trust requirement",
    reliability_score_below_minimum_or_unknown: "below the reliability requirement",
  };
  const excluded = Object.entries(plan.excluded_vendors).map(
    ([vendor, reasons]) => `${vendor} · ${reasons.map((reasonCode) => exclusionLabels[reasonCode]).join(", ")}`,
  );
  byId("excluded").hidden = excluded.length === 0;
  byId("excluded").textContent = excluded.join(". ") + (excluded.length ? "." : "");
  renderModelCalculation(plan, report);
  byId("result").hidden = false;
  message(`Calculated from saved incident revision ${analysis.revision}`);
}

async function calculate() {
  if (!form.checkValidity()) {
    const previous = byId("result").hidden ? "" : " Showing the last valid result.";
    message(`Enter delays of 0–365 days and a budget of ₹0–₹10,00,000.${previous}`, true);
    return;
  }
  const controller = new AbortController();
  currentRequest = controller;
  const approved = [...supplierOptions.querySelectorAll("input:checked")].map((input) => input.value);
  if (approveTrusted.checked) approved.unshift(fixture.trusted_vendor_id);
  const payload = {
    scenarios: [{
      name: "Original and backup supplier delays",
      incumbent_extra_days: incumbentDelayInput.valueAsNumber,
      suppliers: [{vendor_id: fixture.trusted_vendor_id, extra_days: delayInput.valueAsNumber}],
    }],
    sourcing_policy: {
      ...fixture.sourcing_policy,
      approved_vendor_ids: approved,
      max_relationship_premium_inr: budgetInput.value,
    },
  };
  try {
    const analysis = await request(`api/v1/incidents/${incidentId}/what-if`, payload, {signal: controller.signal});
    if (!controller.signal.aborted) {
      renderResult(analysis);
      const row = analysis.robust_recommendation.scenario_coverage[0];
      byId("recovery-minimum").textContent = "Minimum needed from the original supplier: "
        + row.minimum_original_supplier_units + " units by " + fixture.deadline
        + ". Eligible on-time backup capacity: " + row.eligible_backup_capacity + " units (subject to confirmation).";
      byId("confirmation-cutoff").max = fixture.deadline + "T23:59";
      reviewedScenario = {comparison: payload, result_hash: analysis.result_hash};
      queueButton.disabled = false;
    }
  } catch (error) {
    if (!controller.signal.aborted) message(error.message, true);
  }
}

function scheduleCalculation() {
  reviewedScenario = null;
  queueButton.disabled = true;
  byId("recovery-status").textContent = "";
  clearTimeout(timer);
  currentRequest?.abort();
  updateArrivals();
  message("Recalculating…");
  timer = setTimeout(calculate, 180);
}

async function start() {
  try {
    fixture = await request("demo/fixture");
    restoreDefaults();
    const saved = await request("api/v1/incidents/ingest", fixture.intake, {
      headers: {"Idempotency-Key": "sourcing-dashboard-demo"},
    });
    if (!saved.report) throw new Error("The demo report is still processing. Refresh to retry.");
    incidentId = saved.incident_id;
    const evidence = saved.report.extractions.find((notice) => notice.notice_id === saved.report.selected_notice_id);
    incumbentArrival = evidence.revised_arrival;
    byId("demand").textContent = `${fixture.quantity} units`;
    byId("deadline").textContent = dayFormat.format(dateFromIso(fixture.deadline));
    const baseline = saved.report.recommended_plan.allocations;
    byId("baseline-order").textContent = baseline.map((row) => `${row.units} from ${row.vendor_id}`).join(", ");
    byId("baseline-cost").textContent = money.format(saved.report.financial_breakdown.backup_cost);
    byId("inputs").disabled = false;
    byId("reset").disabled = false;
    scheduleCalculation();
  } catch (error) {
    message(error.message, true);
  }
}

form.addEventListener("input", scheduleCalculation);
form.addEventListener("submit", (event) => event.preventDefault());
byId("reset").addEventListener("click", () => {
  restoreDefaults();
  scheduleCalculation();
});
start();
