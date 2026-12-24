# Phase 8 · Synthetic decision and approval replay

Complete through batch 4 on the local Phase 2–7 snapshots. The simulation ends 30 June 2027. It writes only offline artifacts. No inbox, real signature, reservation, external order or production approval is involved.

## Run and verify

From the Saviours root with the same Python environment used for Phase 7, run these commands.

```powershell
python backend/sourcing_demo/scripts/phase8.py
python backend/sourcing_demo/scripts/phase8.py --verify
python backend/sourcing_demo/scripts/phase8.py --repeat
python -m unittest discover -s tests -p test_phase8.py
```

The first command creates a temporary snapshot under outputs/phase8, validates every batch and publishes the database, 25 synthetic CSVs and validation.json. Verify reopens the published database read-only, reruns assertions and checks input and artifact hashes. Repeat additionally rebuilds an isolated copy for exact comparison. The acceptance counts are specific to the current source release. Use a new baseline review if the upstream datasets change.

## Follow one case

Start with current_cases.csv for one row per incident. The policy recommendation and the selected option can differ. Use reviewer_choices.csv to see both prices and service estimates, then join selected to comparisons.option_id and plan to option_allocations.plan. Amounts are INR paise. Divide service basis points by 100 to obtain percentages. Use executions.csv for simulated actions. The 3,725 rows include routine workflow decisions, with only 11 simulated purchases.

For INC-HIST-044761/2 the recommended SUP-0355 allocation costs 2,344,859 paise with 71% modeled service. A simulated reviewer chooses SUP-0255 at 2,418,252 paise and 78% service. Total modeled cost rises from 2,644,627 to 2,690,856 paise. This synthetic preference requires at least five percentage points of gain and at most 2% higher expected cost. The review uses the revised allocation and spend before signing. This preference is illustrative.

## Implementation and validation

| Batch | Source relationships and method | Checks |
|---|---|---|
| 8A–D | Join Phase 2 facilities, Phase 3 plants and materials, Phase 4 agreements, Phase 5 notices and inventory, Phase 6 requirements and Phase 7 cases. Keep intake separate from the 840 later quote versions. | Reconcile identity, contract validity at order, shortages and gross exposure. Reject future evidence and history. Keep reported ETA separate from legal due date. |
| 8E–H | Apply 16 policies to intake and Phase 7 scenarios. Use Phase 6 qualifications, quotes and allocations. Prefer eligible options in Phase 7 financial rank order. | Reconcile 3,847 allocations and costs. Block unverified reduction and cancellation, incomplete coverage and invalid quotes. A held recommendation cannot execute. |
| 8I–L | Route scoped signoffs across five plants using Phase 7 authority ceilings on the larger of spend and baseline exposure. Apply delegation, deadlines and escalation. | Verify reviewer scope, effective dates, required signatures, snapshot digest, timing and spend. Request identifiers and version keys prevent repeated execution. |
| 8M–P | Join observed messages through intake and preserve Phase 6 negotiation revisions. Generate internal and supplier drafts, audit events, simulated execution comparisons and dated questions. | Validate draft recipients, no future quotes, approved quantities including excess, separation of reference outcomes and split consistency. |

### Modeling decisions and limits

- Use the source notice day for intake and Phase 6 decision day for quotes. Supplier identity and stock remain intake snapshots. Case-to-order links support multiple orders. The current source incidents each identify one PO. Historical timelines and quote revisions come from source simulations. An initial hold cannot authorize an order. Later quotes are independent replay evidence, even when a request was held.
- Risk points weight production 25%, financial exposure 20%, shortage and customer impact 15% each, sourcing 10%, prior delivery reliability, contractual exposure and uncertainty 5% each. Prior complete arrivals are compared to original order due dates. A score of 50 on the reliability component represents absent history for 213 cases. Financial ratios only use published periods. Supplier default risk and shared disruptions are contextual fields. The score is a heuristic. This snapshot has no critical scores. The critical deadline is tested separately.
- Confidence below 0.85 or baseline exposure above 85,000,000 paise requires review. Partial financial estimates and unconfirmed stress alerts remain on hold. The 8,920 source conflicts are ETA revisions. Unauthorized sender disputes are exercised with temporary test rows. There is no universal conflict resolver for arbitrary real email.
- Additional operational actions without sufficient feasibility evidence remain unpriced or review-only. Phase 7 screens each case independently. No portfolio budget reservation is implied. The replay does not optimize new supplier combinations.
- Day-level inputs use simulated local times in Asia/Kolkata. A daily duty roster starts at 09:00 with a modeled 18:00 order cutoff. Deadlines use the earliest applicable limit, including 1, 4, 8 or 24 elapsed hours by severity. Signatures occur sequentially. Synthetic returns, rejections and escalations are deterministic functions of the version identifier. Escalation ends the simulated attempt. Employee identifiers and mailboxes represent fictional roles.
- Drafts use templates. The external draft requests clarification without promising payment, cancellation or acceptance. Internal drafts record the recommendation before the review. Approving an action never sends a message. Execution is a separate simulation from Phase 6. Only matching plans show reference outcomes. Realized savings stay unknown.
- For evaluation, use questions.csv and application_inputs.csv with authorized, time-filtered source evidence. Keep answer_keys.csv, decisions, later replies and outcome tables outside model inputs. Each incident stays in one split by intake day. Training precedes 2026, validation covers January–June 2026, test covers July–December 2026, stress covers 2027. The 91,569 prompts use ten templates and programmatic labels. These are regression fixtures. Independent human review, free-form inbox evaluation, live approval controls and model accuracy testing remain outside the dataset build.

## Checkpoint

All four stages passed with source hashes unchanged and an exact repeat build. The next development phase awaits approval.
