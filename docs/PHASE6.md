# Phase 6 | Offline sourcing and mitigation

All records are synthetic. Start with outputs/phase6/recommendations.csv and selected_lines.csv. The authoritative snapshot is synthetic_phase6.sqlite. Review permissions remain required. No email, live reservation, supplier commitment or purchase is created.

## Reproduce

From Saviours, use Python 3.11+ with SciPy (tested with 1.18.0 and bundled HiGHS). Keep the validated Phase 2 through Phase 5 databases in place. The first command rebuilds and publishes. The second verifies saved files. The third builds a temporary replica and compares hashes.

```powershell
python backend/sourcing_demo/scripts/phase6.py
python backend/sourcing_demo/scripts/phase6.py --verify
python backend/sourcing_demo/scripts/phase6.py --repeat
python -m unittest discover -s tests -p test_phase6.py
```

## Interpretation and assumptions

- **6A–D** use all 9,241 incident assessments and generate sourcing cases for 840 positive incremental shortages. Demand is the running peak of the additional gap. Only increases create new obligations. The 5,465 supplier capabilities link material, plant, approved dates and certificate. Engineering drawings and customer-specific exceptions still require verification. Calendar availability uses effective scheduled minutes with prior utilization lagged two months and conservative defaults when history is missing. The weekly stock pool is shared by site and material. Only production resources create additional stock. Dispatch sites use existing stock and brokers require source verification.
- **6E–H** simulate next-day RFQ responses from commercial contacts. Synthetic stock, market movement, utilization, urgency, standing discounts, base-pack volume tiers and negotiation determine two price revisions. Monetary amounts use INR paise and rates use basis points. The fixed freight quote covers the offered tranche. Phase 2 transit and Phase 3 inspection determine usability. History includes only previously released orders. The OTIF field measures full physical arrival by contract deadline, with rejection rates tracked separately. Active shared-zone and common-input exposures can exclude offers. Financial snapshots must have been available on the request date.
- **6I–K** preserve Phase 4 review requirements. Cancellation and reduction remain unknown. Incremental spend assumes no original-order credit. Conditional adjustment assumes the full target can be removed at original price. No unverified recovery or cancellation saving is booked. Internal transfers, substitution, rescheduling and expedite leads remain review-only when evidence is missing. Purchase and freight comprise modeled landed cost. Unquoted duties, qualification, storage and financing are outside this estimate.
- **6L–N** compare greedy, earliest delivery, cost MILP and reliability-weighted MILP. Each candidate supplies one tranche. Integer packs, minimum lots, fixed freight and cumulative delivery constraints apply. Each deadline receives the maximum feasible coverage up to demand. Plans rank by peak unmet demand, then landed price and simulated service. Optimization is per incident in chronological order with prior bookings deducted. It does not jointly optimize all incidents. Cost optimality applies only to the modeled offers. The 151 tractable cases include empty offer sets.
- **6M** uses 100 seeded trials per plan with 4% shared zone disruption, 2% failure, smoothed historical timeliness and simulated rejection. These are illustrative assumptions. Uncovered quantity scales the Phase 5 loss estimate linearly, so partial source estimates remain incomplete. Mean and tail costs are screening estimates. They do not establish realized savings.
- **6O–P** use a counterfactual coverage drill. Full plans receive simulated approval irrespective of business profitability. Partial plans are held for replanning. Lot and machine reservations are debited once and simulated replacement orders receive a separate delivery draw. Execution delivery denotes usable day. Outcome savings compare plans against greedy procurement only. Historical losses remain unknown. Never treat the replay as a live buying instruction.

## Validation checkpoint

Two builds produced identical database and CSV hashes. Of 840 cases, 834 covered the full schedule, three covered part and three lacked an offer. Simulated execution met every deadline in 632 cases, fell short in 202 and held six. The validation manifest contains source digests, checks, record counts and export hashes. Original data are attached read-only.
