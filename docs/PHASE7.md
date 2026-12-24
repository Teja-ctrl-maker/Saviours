# Phase 7 financial replay

All values are synthetic. Monetary fields use integer INR paise and rates with the bp suffix use basis points (100 equals one percent). The offline cutoff is 2027-06-30. No writes to upstream databases, approvals, supplier orders or email.

## Run from Saviours

Use the existing Phase 2 through 6 snapshots and Phase 6 validation manifest.

```powershell
python backend/sourcing_demo/scripts/phase7.py
python backend/sourcing_demo/scripts/phase7.py --verify
python backend/sourcing_demo/scripts/phase7.py --repeat
python -m unittest discover -s tests -p test_phase7.py
```

The builder stages a temporary database and checks each batch before continuing. Publication follows integrity checks and a second input hash check. Verification compares stored hashes and reruns SQL assertions. Repeat builds a separate copy for byte comparison. The expected counts apply to this source snapshot.

## Batch responsibilities

| Batch | Coverage | Check |
|---|---|---|
| 1 A–D | Cost centers and PO prices, line downtime, sales margin, incident exposure | Reconcile Phase 3 plant and material costs with Phase 5 orders and Phase 6 requirements |
| 2 E–H | Phase 4 claim events, Phase 5 quality costs, backup and excess costs, dated payments | Compare paid and recovered amounts with claims and reconcile each plan to Phase 6 landed spend |
| 3 I–L | Phase 2 supplier ratios and advance risk, ledger allocation, alternatives, tail losses | Reject future financial data, duplicate shared job expense and inconsistent scenario totals |
| 4 M–P | Plant budgets and authority, rankings and review, execution comparison, dated evaluation labels | Validate review triggers, spend, simulated outcomes and incident coverage |

## Reading outputs/phase7

Start with recommendations.csv. Join scenario to scenarios.id and plan to offer_cost.plan for supplier allocations. Compare rankings at weights 0, 50 and 100. The default score gives equal weight to mean loss and average loss in the worst 5 percent of draws. Each plan reuses 100 Phase 6 trials ten times with seeded 80 to 120 percent cost multipliers. These are sensitivity estimates with limited independent evidence. WAIT uses baseline idle cost plus customer liability. Service is the share of trials without shortfall. RETAIN keeps the original order and buys backup stock. Only full planned coverage qualifies for RETAIN. REDUCE_HALF and CANCEL model hypothetical credits on overlapping quantities with a 2 percent fee and cannot be selected.

The modeled total includes landed spend, residual disruption, holding at 8 percent annually, financing at 12 percent, writeoff and expected advance loss where applicable. Supplier default probability is a heuristic with 60 percent loss given default. Potential recoveries and revenue at risk do not reduce or increase the baseline. Historical ledger and quality estimates are separate. Use attribution for shared job costs. Avoid summing competing scenarios. Partial costs require review and missing benefits remain blank.

Budgets use INR 500,000 plus 10 percent of the previous available purchase month per plant. This is a per-case screen without cumulative reservations. Authority tiers are illustrative. Baseline exposure above INR 850,000 or confidence below 0.85 requires review. SCREENED does not authorize action. Settlement follows the original Phase 6 simulation, which may differ from the financial recommendation. Realized loss is unknown. Evaluation labels use training before 2026, validation through June 2026, test through December 2026 and stress from 2027. Keep outcomes and later claim events out of decision inputs.

Example INC-HIST-006423 selects FAST with SUP-0238 for 44 units. Purchase 37,708 plus freight 75,025 equals 112,733 paise. Modeled cost 183,219 against waiting 1,180,000 gives projected benefit 996,781 paise pending procurement consent.
