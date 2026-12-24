# Project structure

```text
frontend/
├── railway/                 Main dashboard and Approvals
└── what_if/                 Scenario dashboard
backend/
├── app/                     FastAPI routes, configuration, and dashboard persistence
└── sourcing_demo/           ERP assessment, sourcing model, and reply workflow
database/
├── schema/
│   ├── dashboard.sql        Incidents, audit events, and sample approvals
│   └── what_if.sql          What-if storage and workflow tables
└── fixtures/
    └── erp_agreements/      Synthetic PO reference, generated agreements, and sample replies
data/                        Synthetic purchase-order, supplier and What-if input files
SupplyGuard_Alternate_Suppliers/   Standalone sourcing benchmark and generated evaluation reports
tests/                       Application and approval workflow checks
Dockerfile                   Railway build and startup
```

| File | Responsibility |
| --- | --- |
| `frontend/railway/index.html` | Dashboard, New disruption, Approvals, and Dataset Evaluation. |
| `frontend/railway/incidents.js` and `approvals.js` | Tracked incidents, full reply previews, and approval actions. |
| `frontend/what_if/dashboard.js` | Sends scenario inputs to FastAPI and shows penalties, backup cost, exposure, and shortage. |
| `backend/app/main.py` | Starts FastAPI and serves the dashboard, API, and benchmark results. |
| `backend/app/linked_disruptions.py` | Resolves a purchase order’s MSA, saves the cited assessment, and returns the report. |
| `backend/app/email_approvals.py` and `sample_replies.py` | Verify the approval key and serve the shared queue. Sample replies record review without email delivery. |
| `backend/app/config.py` and `db.py` | Locate and open the dashboard’s SQLite database. |
| `backend/sourcing_demo/site.py` and `linked_erp.py` | Build temporary demo databases from the bundled inputs at startup. |
| `backend/sourcing_demo/backend/` | Runs the penalty and sourcing calculations, manages the email workflow, and stores the Gmail delivery receipt. |
| `backend/sourcing_demo/scripts/seed_msa_samples.py` | Runs ALPHA, BETA, and GAMMA and queues their sample replies for review. |
| `database/schema/` | SQL definitions used when SQLite creates or opens its stores. |

## Run and test

From the project root, install `requirements.txt` and run `python -m uvicorn backend.app.main:app --port 8000`. The earlier command `python -m uvicorn app.main:app --port 8000` also works. See [the README](../README.md) for the demo seed command and approval configuration.

Run `python -m unittest discover -s tests` to exercise the reply and approval flows.

## Data and runtime storage

The dashboard reads from the backend, which opens SQLite using the configured `DATABASE_PATH`. The database defaults to `supplyguard.db` for local runs. The embedded email workflow stores reviews and deliveries in `supplyguard_email_workflow.sqlite` beside the dashboard database. On Railway, both files live on the attached volume. The What-if simulation and bundled ERP reference use temporary databases.

The synthetic PO-linked agreements and examples in `database/fixtures/erp_agreements/` are tracked inputs. Local approval and incident databases are generated when you run the app.

## Offline synthetic supplier pilot

Run these commands from the repository root using Python 3.10 or later.

```powershell
python backend/sourcing_demo/scripts/supplier_pilot.py
python -m unittest discover -s tests -p test_supplier_pilot.py -v
```

The generator reads only scenarios.jsonl and offers.jsonl under SupplyGuard_Alternate_Suppliers/data/alternate_suppliers. It rebuilds outputs/supplier_pilot/synthetic.sqlite and synthetic_comparisons.csv locally. These files are separate from the app and are ignored by Git.

- The relationships table links suppliers, materials and plants. Scenarios link each PO to its incumbent and contract reference. Offers are identified by scenario and quote together. The same quote can recur across independent scenarios. Never add their capacity together.
- The pilot assumes incumbent qualification covers the order through its deadline. Other relationships can have expired or missing qualification. These assumptions cannot establish actual vendor compliance.
- Seed 4207 generates historical orders, split receipts and defects. Each supplier has a shared delivery tendency and a simulated 9% monthly chance of disruption. A disruption raises delay, split and defect rates. Material quality varies by supplier and material. These choices are illustrative and have not been calibrated against real records.
- Use the comparisons view for decision-time questions. Raw tables also contain future events. Each result covers one PO and supplier. OTIF counts lines delivered in full by their due date among lines due in the prior 365 days through the decision date, inclusive. Inspections occur on receipt. Rejection rate counts rejected units over received units for those lines. Blank rates mean missing evidence. Sample sizes matter.
- The pilot uses select_alternate_supplier.rejection_reasons plus qualification at decision time and enough confirmed units in one quote. It displays the lowest eligible price per supplier including fixed freight in paise. Split sourcing, penalties and total exposure are outside this comparison. The offers.exclusions field explains failed checks. Review future observations separately from decision evidence.
- tests/test_supplier_pilot.py checks relationships, receipt quantities, missing evidence, decision dates, late partial deliveries, eligibility and prices. These tests measure internal consistency only.

Example query for synthetic alternatives

```sql
SELECT supplier_id, quote_id, due_lines, otif_pct, reject_pct, landed_paise
FROM comparisons WHERE po_id='PO-000020' AND role='ALTERNATE'
ORDER BY landed_paise;
```

## Phase 2A synthetic supplier master

From the project root run the following commands with Python 3.10 or later.

```powershell
python backend/sourcing_demo/scripts/supplier_master.py
python -m unittest discover -s tests -p "test_supplier_*.py" -v
```

The generator uses supplier_pilot.read_rows to read the original scenario and offer JSONL files. generate creates the profiles, build applies SQLite constraints and validate reconciles supplier aliases and material counts with both source files before export. tests/test_supplier_master.py also exercises corrupted inputs and repeatability. Rebuilding replaces only the dedicated generated files in outputs/supplier_master/.

| Output | Meaning |
|---|---|
| suppliers.csv | One row per company. Join on supplier_id and retain legacy_name for source documents. Legal and trade names are fictional. |
| corporate_groups.csv | Fictional holding companies. Join group_id to parent_company_id. A blank parent means independent in this simulation. |
| common_ownership.csv | Each pair of companies with the same parent appears once. |
| category_evidence.csv | Counts of scenario orders and offer rows by supplier and material family, including expired and unconfirmed offers. These are observations of commercial activity only. |
| synthetic_master.sqlite | The three base tables and common_ownership view for local SQL analysis. |
| validation.json | Snapshot date, seed, distributions, overlap scenarios and CSV digests. |

### Assumptions and boundaries

- The synthetic snapshot represents 31 December 2026. Never assume these ownership links were known at an earlier decision date. Use the overlap list for exploration only. It compares distinct companies with CONFIRMED service rows and makes no checks on remaining stock, quote dates or eligibility.
- All 500 legacy companies have Indian private limited aliases. Their modeled headquarters are in India. The 200 UP- candidates include international companies and have no direct buyer onboarding or confirmed dependency links. Last verification refers to a simulated profile check. Blank means unknown.
- The primary category uses the most incumbent order rows, then the most quote rows, then the alphabetically last family to break ties. Existing catalog patterns are highly repetitive. Other observed categories remain available. No factory capability is inferred.
- Parent groups span two to five firms within one sector. Profile probabilities vary with group membership. Archetype determines company age range, business type and median headcount. A lognormal draw varies headcount. Small is below 100 employees, medium is 100–999 and large is 1,000 or more. These are internal bands.
- Seven structural profiles are modeled. Distress, overload, preferred status and other changing conditions require later evidence. No real supplier records were verified or used for calibration. The dashboard and live sourcing workflow do not read this snapshot.

Example query for reviewing common ownership in either direction

```sql
SELECT * FROM common_ownership
WHERE supplier_a='SUP-0141' OR supplier_b='SUP-0141';
```

## Phase 2 supplier dataset

The offline builder creates a 2024–2026 simulation. Use [the Phase 2 guide](PHASE2.md) for data definitions, limits, and SQL examples. The runtime application and Railway volume are independent of this dataset.

```text
backend/sourcing_demo/scripts/
    geography.py             GeoNames ingestion and Natural Earth boundary checks
    facilities.py            Sites, workforce, infrastructure, routes and exposure
    supplier_operations.py   Finance, production resources, qualifications and terms
    supplier_history.py      Orders, inspections, settlement and simulated messages
    phase2.py                Build, validate and export
database/schema/phase2_site_metrics.sql   Functions, workforce, transfer evidence and analytical views
tests/test_phase2.py          Offline integration and corruption tests
outputs/geography/            Geographic references, sources and validation report
outputs/phase2/               Synthetic SQLite database, CSV views and validation report
```

Run the master builder before the Phase 2 entry point. The Phase 2 entry point validates geography before creating business records. Generated outputs and downloaded reference files remain local.

## Phase 3 buyer inventory and production

See [Phase 3 data guide](PHASE3.md) for generation order, query examples, reporting units, assumptions and limitations. This pipeline runs separately from the application.

```text
backend/sourcing_demo/scripts/
    phase3.py                Chronological model, policy and paired disruption scenarios
    validate_phase3.py       Source joins, lot replay, validation and CSV exports
database/schema/
    phase3.sql               Buyer, BOM, scheduling, ledger and replenishment schema
    phase3_reports.sql       Derived service, inventory, exposure and benchmark views
tests/test_phase3.py         Policy, corruption, cutoff and integration tests
outputs/phase3/
    synthetic_phase3.sqlite  Offline snapshot with 2024–2026 history and 2027 simulation
    validation.json          Source and output checksums, quantities and exceptions
    *.csv                    Labeled analytical extracts
```

Run `python backend/sourcing_demo/scripts/phase3.py` from the project root after Phase 2. The generator reads the Phase 2 SQLite snapshot and scenarios.jsonl. The validator runs before publication. Run `python -m unittest discover -s tests -p test_phase3.py -v` after generation to include the snapshot checks.

## Phase 4 offline contract simulation

See [Phase 4 guide](PHASE4.md) for the reproduction commands and assumptions.

```text
backend/sourcing_demo/scripts/
    phase4.py               Build, reconcile, publish and verify the snapshot
    contract_rules.py       Decimal remedies, change precedence, permissions and as-of lookup
    contract_documents.py   Agreement PDF rendering and clause text verification
    validate_phase4.py      Cross-phase checks and chronological cap replay
database/schema/phase4.sql  Contract tables, citation, claims and exposure views
tests/test_phase4.py        Rule examples, corruption controls and snapshot checks
outputs/phase4/
    synthetic_phase4.sqlite Local synthetic database, separate from operational stores
    contracts/              Versioned PDFs and change annexes
    *.csv                   Eight labeled extracts for inspection
    validation.json         Checks, counts, evidence gaps and hashes
    vendor/                 Local PDF dependency, excluded from source control
```

Run `python backend/sourcing_demo/scripts/phase4.py --verify` with the PDF dependencies configured. The build depends on the validated Phase 2 and Phase 3 snapshots and the existing demo agreement register and PO price references.

## Phase 5A–5E disruption simulation

[Phase 5 guide](PHASE5.md) covers scenario assumptions, validation and the order snapshot API.

```text
backend/sourcing_demo/scripts/
    phase5.py               Read-only imports, historical lookup, build and verification CLI
    disruption_events.py    Network exposure, upstream propagation and weekly order scenarios
    validate_phase5.py      Cross-phase integrity checks and daily capacity replay
database/schema/phase5.sql  Event, site, route, order and scenario tables and reporting views
tests/test_phase5.py        Timing, buffer, overlapping shock and corruption tests
outputs/phase5/
    synthetic_phase5.sqlite Offline simulation with separate replay and stress cases
    validation.json         Source hashes, counts, checks and output hashes
    *.csv                   Nine labeled extracts, including forecasts and outcomes
```

Run `python backend/sourcing_demo/scripts/phase5.py --verify` from the project root to validate the saved snapshot against Phases 2–4.

## Phase 5F–5P supplier contacts and incident intelligence

The [Phase 5 guide](PHASE5.md) documents the full pipeline, evidence lookup and validation limits.

```text
backend/sourcing_demo/scripts/
    supplier_contacts.py     Build directory, permissions and escalation routes. Verify source lineage.
    incident_messages.py     Generate thread text, CSV evidence payloads and fact annotations.
    incident_risk.py         Project stock, estimate costs, compare options, route reviews and draft replies.
    incident_pipeline.py     Build, verify, repeat and query the point-in-time decision context.
    validate_incidents.py    Validate identity, evidence, quantities, timing, finance and outcome isolation.
database/schema/incident_intelligence.sql   Incident tables and reporting views
tests/test_incident_intelligence.py         Role, threshold, simulation and integrity regressions
outputs/phase5/contacts/                    contacts.sqlite, directory extracts and validation.json
outputs/phase5/intelligence/                incidents.sqlite, case extracts and validation.json
```

After validating 5A–5E, run supplier_contacts.py before incident_pipeline.py. Both steps use read-only source attachments. Generated snapshots remain local and separate from the operational system.

## Phase 6 offline sourcing

See [Phase 6](PHASE6.md) for dependencies, assumptions and run commands.

- backend/sourcing_demo/scripts/phase6.py builds, ranks, simulates approvals and execution, verifies and publishes the six-source snapshot.
- backend/sourcing_demo/scripts/sourcing_availability.py models calendars, technical screening, inventory, risk history, RFQs and prices.
- backend/sourcing_demo/scripts/sourcing_optimizer.py implements greedy and mixed-integer allocation, exhaustive references and risk trials.
- database/schema/phase6.sql defines the sourcing tables and reporting views.
- tests/test_phase6.py checks optimization and snapshot invariants.
- outputs/phase6/ holds synthetic_phase6.sqlite, thirteen labeled CSV extracts and validation.json.

Run `python backend/sourcing_demo/scripts/phase6.py --verify` from Saviours.

## Phase 7 synthetic financial replay

- backend/sourcing_demo/scripts/phase7.py runs stage, simulate, decide and audit across read-only Phase 2–6 inputs.
- database/schema/phase7_1.sql through phase7_4.sql define costs, claims and cash flows, scenarios and ranking with validation after each batch.
- tests/test_phase7.py checks rounding, tail estimates, snapshot links and corrupted coverage.
- outputs/phase7/ contains synthetic_phase7.sqlite, 16 labeled CSV exports and validation.json.
- [Phase 7 guide](PHASE7.md) explains the assumptions and run sequence. Run `python backend/sourcing_demo/scripts/phase7.py --verify` from Saviours.

## Phase 8 decision and approval replay

- backend/sourcing_demo/scripts/phase8.py runs stage, workflow, deadline, snapshot and audit. Run `python backend/sourcing_demo/scripts/phase8.py --verify` from Saviours.
- database/schema/phase8_1.sql links the six upstream phases and computes evidence and risk. phase8_2.sql compares feasible options, phase8_3.sql defines authority and approval records, and phase8_4.sql builds drafts, execution history and evaluation questions.
- tests/test_phase8.py checks policy boundaries, time limits, allocation changes, reference integrity and input separation.
- outputs/phase8/ holds synthetic_phase8.sqlite, 25 labeled CSVs and validation.json. Start with current_cases.csv and reviewer_choices.csv. Keep answer_keys.csv out of model inputs.
- [Phase 8 guide](PHASE8.md) describes the build, example, validation and limits.

## Phase 9 knowledge and retrieval

- backend/sourcing_demo/scripts/phase9.py implements the four batch runner, Encoder, case-scoped Retriever, question and benchmark generation and audit. Run `python backend/sourcing_demo/scripts/phase9.py --verify` from Saviours.
- database/schema/phase9_1.sql defines registry and lineage, phase9_2.sql the passage corpus and indexes, phase9_3.sql calculations and counterfactuals, and phase9_4.sql conversation and evaluation partitions.
- tests/test_phase9.py checks cross-phase identity, dates, contract text, scoped search, numerical regression cases, holdouts and corrupt inputs.
- .runtime/phase9/ holds ignored model and runtime dependencies. outputs/phase9/ contains synthetic_phase9.sqlite, vector_index.faiss, 22 CSVs and validation.json. Keep answer keys separate from prompts.
- [Phase 9 guide](PHASE9.md) covers setup, controlled retrieval, execution, evaluation and limitations.

## Phase 10 offline orchestration

- backend/sourcing_demo/scripts/phase10.py implements classify, route, recover, retrieve, answer, replay, evaluate and audit. Run `python backend/sourcing_demo/scripts/phase10.py --verify` from Saviours.
- database/schema/phase10_1.sql defines identities and requests. phase10_2.sql defines the tool registry and transitions. phase10_3.sql builds evidence from read-only Phase 2–9 snapshots. phase10_4.sql handles responses, drafts and authorization references. phase10_5.sql scores the replay.
- tests/test_phase10.py covers routing, role boundaries, recovery, versioned quotations, arithmetic and corrupted data.
- outputs/phase10/ contains synthetic_phase10.sqlite, 16 labeled CSVs and validation.json. Start with reports.csv, then follow the version through sourcing.csv and actions.csv.
- [Phase 10 guide](PHASE10.md) documents execution, validation and limits.

## Phase 11–15 risk explorer

- database/schema/phase11_1.sql and backend/sourcing_demo/scripts/phase11.py build six offline batches. The stage, fit, verify and load_model functions manage time windows, estimates, snapshot checks and trusted local models.
- outputs/phase11/synthetic_phase11.sqlite and validation.json hold derived data and provenance. models/artifacts/phase11 contains trusted local joblib files. evaluation/reports/phase11 contains the registry, benchmark and audit CSV files.
- backend/sourcing_demo/scripts/publish_snapshot.py packages decision-time evidence into data/intelligence.zip. backend/app/main.py mounts backend/app/intelligence.py. The search and replay routes serve frontend/railway/intelligence.html, linked from frontend/railway/index.html.
- tests/test_phase11.py checks boundaries and saved model replay. tests/test_intelligence.py checks the archive and endpoints. tests/test_risk_browser.cjs exercises Edge. tests/check_release.py checks storage, a reference case and optional incident persistence.
- .railwayignore and .dockerignore exclude training outputs and runtime state. See [risk explorer operations](RISK_EXPLORER.md) for reproduction, deployment and current status.
- The local screen endpoint in backend/app/intelligence.py calls the order-specific Planner in backend/sourcing_demo/scripts/incident_risk.py. The New disruption panel in frontend/railway/index.html extracts the revised date and shows the calculation and draft.
- backend/app/quote_review.py provides compare for the local screen endpoint. It reads dated Phase 6 quotes, checks qualification and availability, then calls sourcing_optimizer.solve with the fresh daily demand gaps.
- save_review in backend/app/intelligence.py verifies the preview, then uses backend/app/db.py to store the synthetic assessment for the existing incident and approval screens. The local test database is outputs/phase11/smoke.sqlite.
- backend/app/mitigation.py builds the synthetic final report and unsent supplier draft inside approve_linked_disruption in backend/app/db.py. frontend/railway/approvals.js opens the result after approval. frontend/railway/incidents.js renders the costs, allocation and draft in the incident detail panel in index.html. tests/test_intelligence.py checks the approval transaction and delivery queue.
