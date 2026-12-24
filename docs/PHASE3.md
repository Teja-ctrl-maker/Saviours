# SupplyGuard Phase 3 · Buyer planning and inventory

**Synthetic business data.** January 2024 through December 2026 reconstructs a plausible buyer history using the offline Phase 2 dataset. January through June 2027 simulates forward decisions. The system does not place real orders, authorize substitutions, move goods, access Gmail or change Railway. Dates follow the modeled Indian buyer calendar. A unit is one piece, one metre or one kilogram according to materials.unit. Money is integer INR paise.

## Reproduce the build

Run in PowerShell at the Saviours root. Use the Python environment from the [Phase 2 guide](PHASE2.md) and leave the existing Phase 2 database in place. The Phase 3 code uses the Python standard library and existing project modules.

```powershell
python backend/sourcing_demo/scripts/phase3.py
python -m unittest discover -s tests -p test_phase3.py -v
```

If the source database does not exist, build Phase 2 first. The Phase 3 command loads the Phase 2 database read-only, runs the simulation in a temporary directory under outputs/phase3, validates it, then publishes synthetic_phase3.sqlite, CSV extracts and validation.json. Close any open SQLite viewer or CSV editor before refreshing. The output directory is ignored by Git. To recheck a saved build and refresh its extracts without rerunning the simulation use the following command.

```powershell
python backend/sourcing_demo/scripts/validate_phase3.py
```

Check validation.json for the input and output digests, record counts and exceptions. The benchmark scenarios are separate synthetic cases. The builder reads their inputs and never uses expected plans.

## How to navigate the tables

| Stage | Entities and assumptions |
|---|---|
| 3A | Five buyer plants use the Phase 2 city assignments. Each has inspection, released raw, work in progress, finished, rejected and reserve areas. Each warehouse has eight modeled zones. Inventory is held at warehouse and lot level. The location assignment is a storage preference. The reserve area is available for future physical segregation. |
| 3B | materials preserves 200 IDs and their original units. Dimensions, storage properties and costs are simulation inputs. Plant policies use observed combinations. ABC is based on trailing demand value up to 365 days, using the material reference cost. Engineering criticality sets 99% or 95% service targets. |
| 3C | Each SKU has two intermediate assemblies. bom_explosion expands the version in force on the scheduled date. Revisions preserve the recipe across the 2026 cutover. Quantities use integer units with one additional scrap unit for each full 100 net units per production run. Partial runs can round differently. Intermediate assemblies are made within the same production job. |
| 3D | The simulation creates 120 fictional customers. Each sales record is one product line. A forecast is prepared 21 days ahead. Firm orders arrive 14 days ahead and consume the forecast. Residual forecasts are informational. Only firm demand releases production. |
| 3E | Eight lines per plant run a synthetic seven-day rotating calendar. Daily available minutes are two shifts of 480 minutes less breaks and maintenance. Setup, preparation, assembly and inspection consume 15 fixed minutes plus four minutes per unit. Jobs are sorted by earliest planned start, then buyer priority. Partial production is allowed. Finished units dispatch on completion. |
| 3F | requirements represents unconstrained needs. consumption and ledger record actual accepted issues, scrap and their moving-average cost. The material requirement remains visible when the line cannot operate. |
| 3G | Initial stock is zero. Each Phase 2 shipment enters inspection on arrival. On the next day accepted quantities enter released inventory and rejects return to the supplier. Only released lots can be used. FEFO sorts by expiry. Reservations exist during a single scheduling attempt. Unissued allocations are released before the next attempt. Do not add reservation attempts across jobs as simultaneous balances. |
| 3H | Monthly policy snapshots use the previous 90 days of requirements and up to 35 prior accepted batch lead times including inspection. XYZ uses complete weekly demand buckets to account for weekly production runs. Safety stock candidates include seven days of demand, demand-only, combined variability and an empirical percentile of demand over a rounded average lead time. Sparse history uses the fallback. Reorder points use mean lead demand plus safety. EOQ assumes ₹2,000 ordering cost and 20% annual holding cost. |
| 3I | Weekly projections track buffer breach, physical shortfall, maximum deficit and recovery for the next 14 days. Overdue and unconfirmed supplies are excluded. Forecasts assume full usable delivery until better evidence exists. Negative projected balances represent unmet needs only. shortage_episodes groups consecutive days where pending demand exceeds released stock. |
| 3J | During the forward simulation, new shortages can trigger an internal transfer. The donor must cover its pending demand, next 14 days and buffer. The lowest estimated transfer cost among feasible donors wins. Alternative procurement quotes and substitutes are review options. Only preapproved synthetic equivalents are suggested and testing remains mandatory. Independent weekly replenishment respects capability dates, minimum lots, order multiples and modeled shared resource minutes. |
| 3K | order_risk records the initial contribution at risk once per job, outstanding contribution and the ₹850,000 review threshold. Production loss is capped by unused line minutes. daily_exposure separates modeled idle cost, transfer costs and purchase premiums plus freight. Delayed margin is not realized loss. No customer penalties, supplier recovery, cancellation losses or overtime are booked without evidence. |
| 3L | The validator matches original orders and shipments, verifies material and routing constraints and independently replays each ledger movement at each day close. Unresolved jobs leave automatic retries after 21 days and enter the exceptions queue. They remain open in customer_impact. They no longer compete for stock automatically. |

## Interpretation and limits

Product recipes, line speeds, site specializations, customer priorities and the choice of equivalent materials are modeling assumptions. Material volume and product output targets were fitted to the full historical receipt distribution. This makes the reconstruction unsuitable for measuring out-of-sample predictive accuracy. No actual engineering interchangeability is established. Source capacity after 2026 is an estimated weekly allowance of 3.5 effective supplier days. Historical open PO balances without receipts remain exceptions. The zero-stock start intentionally exposes startup shortages.

The benchmark_stress comparison starts with released inventory minus active backlog on the scenario decision day. The same remaining PO quantity becomes usable one day after the original or revised date. Already overdue supply is hypothetically usable no earlier than the next day. The paired calculation excludes all other future receipts. It uses firm needs for 14 days and historical mean demand thereafter. Its incremental_gap is a difference of peak deficits in the material's own unit. This is a stress test, independent of the operational ledger. The scenarios are never posted as additional stock.

Use daily_stock for end-of-day balances. A job blocked on one component can also have other outstanding requirements with stock on hand. Use shortage_episodes to distinguish a physical gap from a pending requirement. No direct quantity totals should be calculated across units. A single exposure may appear on many daily shortage rows. Sum financial exposure once per job or per line and day as appropriate.

## Example queries

### What would a revised delivery date change?

```sql
SELECT po,plant,mat,unit,decision,remaining,baseline_gap,delayed_gap,incremental_gap
FROM benchmark_stress ORDER BY incremental_gap DESC,po LIMIT 10;
```

### Which source batch went into a finished product?

```sql
SELECT * FROM supply_chain_impact WHERE mat='MAT-0079' ORDER BY day LIMIT 10;
```

### Which jobs eventually recovered?

```sql
SELECT job,ordered,delivered,due,last_attempt,initial_margin_at_risk,unresolved_margin_paise
FROM order_risk WHERE initial_review=1 AND open_units=0 ORDER BY planned LIMIT 10;
```

### How much can be promised at one plant?

```sql
SELECT day,plant,mat,released,hold,open_supply,backlog,safety,above_buffer,position
FROM daily_stock WHERE plant='PLANT-01' AND mat='MAT-0146'
AND day BETWEEN '2027-01-04' AND '2027-01-10' ORDER BY day;
```

Position includes dated, unreceived supply. Check projections for timing and protect pending orders before promising stock.

## Working with the exports

Start with plants.csv and plant_material.csv for the plant hierarchy, then use the following reports.

| Export | Question |
|---|---|
| material_requirements.csv | What material does each product revision require? |
| demand_accuracy.csv | How often is there no order, and how large is forecast error? |
| monthly_usage.csv | How does actual monthly usage differ from scheduled needs? |
| performance.csv and inventory_kpis.csv | How often does demand wait and what is the modeled cost of holding stock? |
| safety_stock.csv | What buffer, reorder point and economic lot apply at the end of June? |
| shortage_forecasts.csv | When did the weekly forward plan predict a shortfall? |
| shortage_episodes.csv | Which consecutive days ended with pending demand greater than released stock? |
| production.csv and customer_service.csv | Which jobs recovered, and were customer commitments met? |
| service_by_period.csv | How does fulfillment vary by year and plant? |
| transfers.csv and replenishment.csv | Which internal and external supply movements were simulated? |
| mitigation.csv | Which sources and review options were considered? |
| exposure.csv | Which incremental costs were modeled by day and plant? |
| benchmark_stress.csv | How much additional peak deficit could each original order delay cause? |
| exceptions.csv | What still needs evidence or manual planning? |

Weekly demand includes repeat OEM products, seasonal quarter-end campaigns and intermittent service kits. The forecast error measure WAPE divides the sum of absolute weekly errors by the sum of actual firm quantities. Phase 3 uses synthetic recipes and one customer order line per job. There is no claim of a measured relationship between real customer demand and the assigned material combination.

The ABC categories use trailing requirement value instead of consumption when production is constrained. The choice prevents stockouts from artificially lowering purchasing importance. XYZ uses complete weeks in a 90-day trailing window. Monthly policy snapshots remain fixed until the next month. The seven-day review interval adds a week's demand to the purchase candidate quantity when the reorder trigger is reached. Prices and quantities are estimates, not vendor commitments.

## Validation and recovery

The independent check in validate_phase3.py compares each accepted or rejected shipment with its original order, checks for overdraw at each warehouse and lot, and verifies end-of-day stock for all 770 combinations. Review also covers bill of materials, line occupancy, timing of releases, transfer conservation, price and quantity units, supplier capacity and forecast consumption. Hold stock received on the last day stays quarantined through the cutoff. Supplier resource limits come from the selected Phase 2 resource. An older implementation could copy a different candidate's weekly limit into the saved record. The capacity provenance check rejects such a discrepancy.

If validation fails, inspect the first check name and offending key reported by the script. Check the Phase 2 input digest and regenerate from the build command after resolving the source discrepancy. Unsuccessful simulation and validation runs discard the staging directory and leave the prior published dataset untouched. Avoid interpreting an old validation report as evidence for a new build. Verify hashes with the snapshot tests.

## Local verification checkpoint

The 42-month build uses 109 product variants across 40 production lines. The final run reconciled 59,074 historical purchase orders and 68,374 receipt batches. The ledger replay covered 611,845 transactions and 983,290 daily balances. All 27 SQL checks and the 69-test Python suite passed. The generated snapshot includes 19 labeled CSV extracts.

The policy history covers 14,075 stable, 12,419 moderately variable, 5,052 intermittent or highly variable, and 794 zero-demand plant-material months. Combined safety stock was selected 25,244 times, empirical protection 4,776 times and the sparse-data fallback 2,320 times. The constant lead-time method is covered by a dedicated formula test.

For 26 of the 1,500 paired PO cases the revised delivery increased the simulated peak deficit. Five changed from no deficit to a positive one. For example, PO-000487 changes from no gap to an 85-piece gap at PLANT-05 beginning on 26 November 2026. This comparison is conditional on no other future supply.

The exception register contains 190 unconfirmed Phase 2 balances and 2,713 jobs that exhausted retries. Of those jobs, 2,052 occurred in 2024, 471 in 2025 and 190 in 2026. Treat these as reconstruction limitations. The concentration in the first year is consistent with the zero-stock start, but does not isolate its causal contribution. Thirteen final-day receipts remain on hold. These are simulation outcomes, not measured plant performance.
