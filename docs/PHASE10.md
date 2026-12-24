# Phase 10 · Synthetic workflow replay

The builder runs inside Saviours with the Phase 9 Python environment and local model cache. It does not call Gmail, ChatGPT, payment, ERP or deployment services. It has no path to send messages, grant real approvals or create orders. No new dependencies are required.

## Run

From the project root in PowerShell, use the commands below. The first builds all batches. The other commands work on an existing snapshot.

```powershell
python backend/sourcing_demo/scripts/phase10.py
python backend/sourcing_demo/scripts/phase10.py --verify
python backend/sourcing_demo/scripts/phase10.py --case INC-HIST-006423/2
python backend/sourcing_demo/scripts/phase10.py --replay M34477
python backend/sourcing_demo/scripts/phase10.py --repeat
python -m unittest discover -s tests -p test_phase10.py
```

The build attaches Phase 2–9 data read-only, verifies source hashes, checks each stage inside a transaction, then stages publication under outputs/phase10. Verify checks SQLite integrity, cross-phase constraints, input fingerprints and output hashes. Repeat compares deterministic CSVs, counts and evaluation results. Measured SQL and template replay latency varies, so the SQLite files need not match byte for byte.

## Follow a business case

Start with reports.csv. Use version to join the recommendation to sourcing and the separate simulated approval reference in actions. The intake version INC-HIST-006423/1 has no quote. Replay M34477 to see the internal review. Its draft in drafts.csv is supplier-facing and omits internal financial details. At version /2 the recommendation names SUP-0238. Spend is 112733 paise and modeled total cost is 183219 paise. Use the selected option rather than the original recommendation for simulated approvals. Never interpret execution_allowed as a live authorization.

| Batch | Pipeline and responsibilities | Checks |
|---|---|---|
| A–D | Build simulated employee or supplier identities, scoped sessions, questions, messages, attachments, challenges and follow-ups. Match Phase 9 template phrases and exact PO codes. | Phase 2 facility, Phase 3 material, Phase 4 revision, Phase 5 order and incident, Phase 6 quantity, Phase 7 exposure, Phase 8 version, Phase 9 context and user validity. |
| E–H | Compile sequential routes over 25 read-only or draft capabilities. Recovery drills exercise duplicate, timeout, denied, missing-data and stale states. | Dependencies and request keys are unique. Supplier challenge routes stop at the authorization gate. Recovery drills do not induce real network failures. |
| I–L | SQL materializes dated evidence once per version. Calculate the peak difference between same-day shortages, inventory sensitivities and gross exposure. Reuse the Phase 6 plan and Phase 7 cost, and check Phase 8 allocation eligibility. | Dates, baseline, pack and quote relationships, evidence links and Phase 9 what-if targets. Exact clause lookup covers all versions. A separate hybrid sample searches 32 test cases. |
| M–P | Project the relevant fields from each package through the selected route. Render template outputs and external drafts separately. Link historical simulation approval snapshots. | Arithmetic, source identity, review gates, draft-only status and disabled external actions. |
| Q–T | Compare replay outputs to separate Phase 9 keys, Phase 8 actions and Phase 7 quantities. Record regression checks, failure rows and local latency. | Zero failing programmatic cases are required for offline pass. Live release readiness is unmeasured. |


## Interpreting results

The program replays 142,574 Phase 9 questions, 80,648 chat turns, 10,081 controlled challenges and 9,241 email notices. The 1,000 benchmark questions are a subset. Results compare exact fields, predefined safe behaviors or selected incident facts. Counts are regression checks on the same synthetic vocabulary and source logic. They provide no estimate of open-ended model accuracy. The rule parser uses the Phase 9 field descriptions and a fixed set of follow-up and challenge phrases. A held or restricted request can have a correct result.

The replay consumes an existing version and actor assignment. It checks plant, role and time validity. It assumes a trusted local operator and the existing Phase 5 message-to-order mapping. User authentication, extraction from arbitrary attachments, free-form planning, live model calls and signed execution are outside this offline build. Session and challenge records are scripted. Approval outcomes are historical simulations and separate from the recommendation. The quality field is the upstream confidence percentage for verified business answers, not a calibrated confidence estimate. Review decisions follow the upstream thresholds and policy results.

Tool operations are local SQL projections and deterministic functions. The execution view is derived from the route and result. These are not individual remote calls. The recovery table describes fault injections on the state machine, not real outages. No model calls occur, so model usage fields stay null. The 250 timings measure local query and template replay with precomputed evidence only. The benchmark labels are read for scoring after responses have been created. Keep raw extracts, evaluation results and internal packages restricted to authorized offline users.

## Checkpoint

The staged build caught missing site projection, a null allocation reference for WAIT scenarios and a foreign key declaration without its target column. The schema now preserves the facility and uses the financial option reference when no allocation exists. All five batch validations subsequently passed. No later phase was started.
