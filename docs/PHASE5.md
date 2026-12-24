# SupplyGuard Phase 5 | Disruptions, supplier contacts and incident intelligence

This offline simulation connects the Phase 2 network to Phase 3 purchase and receipt records and Phase 4 contract decisions. Every business record is synthetic. Coordinates come from the Phase 2 city reference data (GeoNames CC BY 4.0). They represent cities, not surveyed building locations. The cutoff is 30 June 2027. All amounts are integer INR paise. Dates have day precision and event end dates are exclusive.

## Run from Saviours

Use Python 3.11 or later with the standard library. Keep the validated Phase 2, 3 and 4 SQLite snapshots and their validation manifests in their existing output directories. Close open output spreadsheets before refreshing.

```powershell
python backend/sourcing_demo/scripts/phase5.py
python backend/sourcing_demo/scripts/phase5.py --verify
python backend/sourcing_demo/scripts/phase5.py --repeat
python -m unittest discover -s tests -p test_phase5.py -v
```

The first command builds in a temporary directory, runs checks and then replaces the Phase 5 snapshot and labeled extracts. Verification opens the published snapshot read-only. Repeat mode also builds an independent temporary replica and compares its complete manifest including database and CSV hashes. The importer checks source hashes and the lineage between source snapshots. The current acceptance counts are pinned to the validated dataset. Reassess them before using a different population.

## Reading the data

```text
Phase 2 events, dependencies, utilities, routes, capacities, commitments
   -> locations and resource impact -> order/event links
Phase 3 orders and batches + Phase 4 agreement terms, amendments, assessments
   -> purchase_orders, batches, promises and changes
   -> historical decision snapshots | isolated weekly forward scenarios
   -> forecasts, outcomes, release status and validation report
```

| Stage | Data and interpretation |
|---|---|
| 5A | The events table distinguishes 362 canonical Phase 2 events, 5,387 order-level reports and 290 simulated shocks. Report IDs are per order because transport and liquidity messages lack a common event ID. Their onset, duration and actual resolution stay unknown. The timeline view exposes the first and last associated order notices. |
| 5B | Locations follow the actual assigned network node, zone, site or dependency. Geography and routes retain Phase 2 IDs, coordinates and estimated distances. Weather affects the modeled zone. The simulation does not infer flood boundaries or alternative road costs from city proximity. |
| 5C | Facilities record production-minute exposure by event. Backup runtime uses available fuel divided by hourly consumption. Continuity records store electricity, water, staffing and recovery parameters. Transfer review checks capability, approval dates and shared exposure. It cannot promise spare capacity. Projected recovery is a separate planning indicator derived from the estimated event end and Phase 2 recovery hours. |
| 5D | Each upstream shock follows the existing one-tier dependency graph. Exposed days equal the positive difference between duration and buffer days. The sourcing share determines exposed capacity. A fully buffered relationship has no impact start. Switching days and costs remain alternatives without assuming a supplier switch. |
| 5E | Each of 59,915 POs has one assessment. Links can have multiple rows per PO. Aggregate quantities from impacts and group by material and unit. At-risk value equals affected quantity times the original price. It measures order value exposed to a forecast delay and cannot be interpreted as financial loss. |

## Two separate timelines

**Historical replay.** The 59,074 historical POs use their latest recorded commitment as the decision date. Phase 2 selected the dominant disruption per resource month. The replay reconciles all 2,677 affected resource months to that ledger. Potential facility impacts overlap and must not be summed across events. For input shortages, the overlap test starts after the supplier's buffer and ends at the earlier of event recovery or the original deadline plus one day. Of 3,533 existing event-linked POs, 1,584 lack overlap and 1,949 overlap. Neither classification proves causality. The other 5,387 delay revisions retain the order's reported reason only.

**Forward stress.** Each of 26 weekly order cohorts is independent. Seed 5105 selects approximately 35% of orders to initiate a test. The generator selects one of seven shock types and merges common sources by week and type. Other orders at exposed sites can also be affected. These sampling settings are test assumptions, not estimated disruption probabilities. Projected durations range from two to seven days. Direct labor and machine losses range from 30% to 90%. Flood, heat and grid exposure use the facility vulnerability already modeled in Phase 2.

For each scheduled day of the seven-day production window, apply the largest simultaneous capacity loss once. Convert total lost minutes to equivalent daily capacity rounded up. A freight closure announced at order placement starts at planned dispatch, eight days later for this dataset. Add route delay separately. The resulting delay shifts the scheduled arrival. Quality release is projected one day later. A delayed order exposes the whole line under this conservative rule. This approximation does not optimize job sequences, split shipments or mitigation actions. Weekly cases do not carry losses into the next cohort.

The original Phase 3 outcomes and Phase 4 assessed penalties remain unchanged. A stress forecast must never be interpreted as the cause of those baseline outcomes. The performance view therefore leaves forward forecast errors blank. The model does not invent supplier finished stock, work in progress, rerouting quotes, independent verification, precise notification times or recovery probabilities.

## Query a purchase order

```python
from contextlib import closing
from backend.sourcing_demo.scripts.phase5 import connect, snapshot

with closing(connect()) as db:
    print(snapshot(db, "HIST-000002", "2024-01-30"))
    for row in db.execute("SELECT * FROM link_review WHERE po=?", ("SIM-000256",)):
        print(dict(row))
```

For HIST-000002, 220 pieces were in transit and 220 were held for inspection on January 30. The two batches eventually yielded 421 accepted and 19 rejected pieces. An approved extension changes the deadline only when both known and effective. The snapshot function withholds subsequent releases and final penalties. Forward dispatch timestamps are unavailable. They remain null. For SIM-000256, workforce and freight shocks move projected arrival from April 12 to April 24, 2027. The single assessment avoids counting the purchase twice.

## Files and validation checkpoint

Look under outputs/phase5. Start with validation.json and synthetic_phase5.sqlite. The nine CSVs are events, geography, facility_impact, propagation, order_links, forecasts, outcomes, release_status and stress_capacity. Use the forecasts extract for decision-time data. Outcomes and the order_report view contain subsequent evidence. The release_status extract separates physical arrival from usable material at cutoff.

The saved database and extracts passed verification and a repeat build. The checks cover source identity, location and dependency joins, resource losses, notice dates, shipment and release quantities, approved amendments, relief evidence, contract assessments and an independent daily capacity reconstruction. Of 841 forward orders, 321 incurred projected delays and 520 had no modeled delay. Across both timelines 68 orders had multiple event links. There are 314 orders with an outstanding balance and 13 fully received orders awaiting release at cutoff.

The 5A–5E snapshot remains immutable during the subsequent builds. The directory and incident simulation below use it as a read-only source.

## Phase 5F–5P | Offline incident simulation

Run these steps from Saviours after the base simulation. Python 3.11+ with SQLite is sufficient. The first two commands replace their corresponding generated snapshots after validation. The third and fourth verify the published files. Repeat mode also builds a temporary duplicate and compares hashes.

```powershell
python backend/sourcing_demo/scripts/supplier_contacts.py
python backend/sourcing_demo/scripts/incident_pipeline.py
python backend/sourcing_demo/scripts/incident_pipeline.py --verify
python backend/sourcing_demo/scripts/incident_pipeline.py --repeat
python -m unittest discover -s tests -p test_incident_intelligence.py -v
```

### Data flow

```text
P2 supplier, site, historical signals + P4 terms + P5 order links
  -> 5F contact directory, delegated authority and escalation routes
  -> prerequisite validation on P2–P5, contact assignments and roles
  -> 5G–I synthetic threads, CSV attachments, fact spans and revised dates
  -> 5J incident per affected PO with links to each contributing event
  -> 5K–L P3 material demand and supplier/customer contract estimates
  -> 5M–O options, review gates, drafts and evidence-linked follow-ups
  -> 5P original P3/P4 outcomes and separated evaluation labels
```

### 5F | Contacts

The directory in outputs/phase5/contacts/contacts.sqlite covers 500 direct suppliers and 200 upstream candidates. Five corporate contacts and a representative per facility use role-based addresses under reserved .example domains. Names are synthetic and can repeat. Use the contact ID for identity. Headquarters and facility time zones come from Phase 2. English and local 09:00–18:00 hours are defaults. Actual coverage schedules are unavailable.

Each company has six departments. The director heads the executive function. Commercial, quality and contracts report to the director. The account manager supervises logistics and site operations. The director has simulated signing authority. Account managers may negotiate and request extensions. Legal contacts can submit relief requests. Site contacts may report delivery and quality information only for their assigned site. Upstream contacts carry no direct buyer authority. The internal authorization model does not prove real signatures. Unanswered matters escalate after 24 hours and critical matters after two hours. These are modeled service targets. Source timestamps have day precision.

The five CSVs expose the contact list, departments, authority, escalation edges and order assignments. Run supplier_contacts.verify() to recheck the directory before use. permits() checks company, site, role action and date. Contact validation precedes message generation.

### 5G–J | Conversations and evidence

The incident database lives at outputs/phase5/intelligence/incidents.sqlite. It contains 60,215 threads, including 300 unrelated news controls. Source IDs preserve the mapping to all 256,245 original messages. The replay includes 314,966 messages with synthetic names, acknowledgements, updated commitments, provisional language, extension or waiver requests, exceptional-event requests and isolated stress alerts. The generator uses templates and deterministic choices. It does not access Gmail or a language model. One thread identifies one PO. A shared event links related incidents.

The documents table stores 21,881 complete CSV payloads, filenames and SHA-256 hashes. The attachments CSV is an index. These are schedules and inspection evidence. No scanned files or OCR results are simulated. Fact spans are zero-based offsets with exclusive end positions. Source text and labels are generated together. The 8,920 commitment revisions update expected arrival only. The contractual due date still comes from an approved, visible amendment. The buyer's context includes same-day evidence, because no reliable hour ordering exists.

### 5K–L | Interpreting risk

For each affected PO, compare the original and updated release dates with the same previous-day released stock minus backlog. Add only scheduled supply already ordered and firm job demand placed by the decision date. Both forecasts use the Phase 3 schedule as a planning snapshot and stop at the earlier of projected release and 30 June 2027. Missing historical revisions to job schedules cannot be reconstructed. This is a per-PO sensitivity analysis. Do not add overlapping incident costs to estimate a portfolio loss.

The incremental gap is the maximum daily difference in unmet units across the two projections. Newly exposed units are allocated to known job requirements within that day. The cycle minutes and line rate estimate downtime. Customer delivery is approximated by material availability. Phase 4 line formulas estimate customer liability and supplier claim potential before shared annual cap consumption or unapproved relief. Customer margin is separate. Supplier potential never reduces decision-time exposure. The outcomes table and claim_events contain later evidence.

Gross is the modeled subtotal of idle costs and customer penalties. Check cost_scope before interpreting zero. Unallocated shortages and truncated horizons trigger PARTIAL and mandatory review. Actual net loss and avoided loss remain null because no verified mitigation execution or counterfactual savings exist.

### 5M–O | Recommendations and communications

The options table compares waiting with alternative suppliers using the quantity required, pack rules, MOQ, lead time, eligibility, shared infrastructure or dependencies, simulated price and freight. The backup cost comparison assumes the original quantity can be reduced and a timely substitute covers the gap. It uses the positive purchase premium plus freight. Purchase spend is tracked separately. All backups require price and capacity confirmation. A WAIT result is the priced baseline when no cheaper eligible option is supported. Expedite and rescheduling requests remain separately visible. Transfer and substitute candidates are in mitigation_screen. They require further checks. This is single-source screening without split-order optimization.

Confidence 0.70 and 0.90 are rule-based test values. The threshold is below 0.85 or above INR 850,000 in gross exposure. Additional shortage and approval checks can also require review. None of the generated gross subtotals exceeded INR 850,000. Boundary tests exercise the threshold. The decisions table records initial routing. The 4,752 reviews reproduce subsequent Phase 4 amendment and relief decisions. They do not authorize procurement. Every reply and follow-up remains DRAFT_ONLY. Backup quotations and human decisions on proposed purchases remain unconfirmed.

### 5P | Evaluation and audit

The evaluation split uses incident day. Training precedes 2026, validation ends in June 2026, and test includes later historical cases plus 300 negative controls. The 321 counterfactual stress alerts are separate with no fabricated outcomes. A case's incident summary, review outcomes and gold labels must never be provided as model input. These data support evaluation design. They are not measured AI accuracy or independent human labels.

```python
from contextlib import closing
from backend.sourcing_demo.scripts import incident_pipeline as pipeline

with closing(pipeline.connect()) as db:
    context = pipeline.evidence(db, "INC-HIST-000002")
    print(context["order"])
    print(context["attachments"][0]["content"])
    case = db.execute("SELECT * FROM routing WHERE po=?", ("HIST-000121",))
    print(dict(case.fetchone()))
```

The incident database is the full dataset. The eleven CSVs provide summary, inventory, customer impact, financial review, options, historical approvals, response drafts, outcomes, labels, attachment index and a small inbox sample. The two validation manifests document the local acceptance checks. Future model testing should include unseen suppliers, multi-order messages, scanned evidence and human-written examples.
