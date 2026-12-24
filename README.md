# SupplyGuard · Saviours

SupplyGuard helps a procurement team answer three questions when a supplier reports a delay. **Which orders are affected? What could the delay cost? Which backup supplier can meet the deadline?** The dashboard ties the recommendation to inventory, contract clauses, supplier quotes and a human review decision.

**Synthetic demonstration.** Companies, prices, correspondence, contracts and outcomes are simulated. Geographic reference data uses real locations. The local review workflow generates an unsent email draft. No supplier account, Gmail connection, hosted model or Railway deployment is required.

[Quick start](#quick-start) · [Workflow](#from-supplier-email-to-approved-report) · [Dataset phases](#dataset-engineering) · [Full build](#build-the-complete-local-project) · [ML results](#machine-learning-and-evaluation) · [Project files](#folder-structure) · [Tests](#tests-and-troubleshooting)

## Choose a starting point

| Goal | Setup | Where to start |
| --- | --- | --- |
| Browse 10,081 reports for 9,241 POs | Quick start | Risk explorer → search `HIST-058219` |
| Compare a supplier notice with a conflicting PDF | Quick start | What-if → case `SG-74105218` |
| Review a purchase-order agreement and sample receipt | Quick start | Contracts and New disruption → ALPHA, BETA or GAMMA |
| Inspect 1,500 supplier selection cases | Quick start | Dataset Evaluation |
| Change an email’s ETA, recalculate, compare saved quotes and approve a report | Full build and reviewer key | New disruption → Analyze a synthetic supplier email |
| Reproduce training, retrieval and model evaluation | Full build | Phase guides and `evaluation/reports/phase11/` |

The repository includes the compressed decision archive in [data/intelligence.zip](data/intelligence.zip). SQLite source snapshots, vector indexes, trained models, private keys and local reviewer decisions are generated or configured separately. A fresh checkout has no saved reviewer decisions. An incident UUID from someone else’s laptop will only work with their local incident database.

## Quick start

These commands use **PowerShell on Windows**. Run them from a terminal with Git and Python installed. Python 3.12 is used by the Docker image. For the complete offline pipeline, start with **64-bit Python 3.14**, the version used for the recorded ML runs.

```powershell
git clone https://github.com/Teja-ctrl-maker/Saviours.git
Set-Location Saviours
py -3.14 -m venv .venv
$py = (Resolve-Path .venv/Scripts/python.exe).Path
& $py -m pip install --upgrade pip
& $py -m pip install -r requirements.txt
New-Item -ItemType Directory -Force outputs/local | Out-Null
$env:DATABASE_PATH = "$PWD/outputs/local/supplyguard.sqlite"
& $py -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8794
```

Open the [dashboard](http://127.0.0.1:8794/), [example report](http://127.0.0.1:8794/intelligence?po=HIST-058219), [API documentation](http://127.0.0.1:8794/docs) or [health check](http://127.0.0.1:8794/health). A healthy local server returns `status=ok` and `database=ready`. Stop with Ctrl+C before rebuilding the archive.

**Enable local approvals.** Before starting Uvicorn, set a temporary reviewer key in the same terminal. Run the following after stopping the server. The first command generates the key locally and the second copies it for the dashboard. Clear the clipboard after use. Keep the same database path across restarts. In a new terminal, set `$py` and `$env:DATABASE_PATH` again.

```powershell
$env:APPROVAL_API_KEY = & $py -c "import secrets; print(secrets.token_urlsafe(32))"
Set-Clipboard -Value $env:APPROVAL_API_KEY
& $py -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8794
```

The app reads process environment variables. See [.env.example](.env.example) for names. Without a key, the dashboard can display reports and the approval endpoint stays locked.

### Docker alternative for the dashboard

```powershell
docker build -t supplyguard-v3 .
docker volume create supplyguard-data
docker run --rm -p 127.0.0.1:8794:8080 --mount source=supplyguard-data,target=/data -e DATABASE_PATH=/data/supplyguard.db -e APPROVAL_API_KEY supplyguard-v3
```

Set the key in the host shell first if approvals are needed. The image excludes the offline training environment and generated databases. Use the Python build below for fresh expanded-dataset calculations.

## From supplier email to approved report

```mermaid
flowchart TD
  A[Generated supplier email] --> B{Review mode}
  B -->|Replay original| C[Read dated PO revisions and cited evidence]
  B -->|Recalculate impact| D[Validate order and changed arrival date]
  D --> E[Project stock against production requirements]
  D --> F[Apply the applicable agreement and grace period]
  E --> G[Compute additional shortage and gross exposure]
  F --> G
  G --> H[Compare dated quotes, capacity and lead times]
  H --> I[Optimize supplier allocation]
  I --> J[Save for review in SQLite]
  J --> K{Authorized approval}
  K -->|Incomplete evidence| J
  K -->|Approved| L[Final report and unsent supplier draft]
```

### Walk through HIST-058219

1. **Inspect the evidence.** In Risk explorer, open `HIST-058219`. Arvenia Industrial Controls reports a delay affecting 210 kg of `MAT-0002` at `PLANT-01`. The order is due 28 December 2026. The revised arrival is 1 January 2027. Expand agreement `SG-SUP-0244-R2`, section 2.2, page 1.
2. **Compare revisions.** On 21 December the buyer requested quotes. The 22 December assessment uses offers available that day. The explorer also shows dated experimental forecasts and a keyword lookup for contract, supplier, shortage, exposure and cost. Its ChatGPT handoff copies text for manual review.
3. **Run a fresh calculation after the full build.** Open **New disruption → Analyze a synthetic supplier email → Load example → Recalculate impact**. The browser checks the generated message and accepts changes to the arrival date only. It sends the order ID and date to FastAPI. Changes to quantity, material or unrelated text require separate verification.
4. **Check inventory and costs.** The planner compares two daily stock projections using opening stock, backlog, known inbound orders and scheduled jobs. It assumes material becomes usable the day after arrival. Additional shortages drive idle costs and customer liabilities. Potential supplier charges are reported separately.
5. **Review the allocation.** At the follow-up date, the solver checks quote revisions, expiry, supplier qualification, available quantity, pack size, minimum order and usable date. It maximizes coverage at each deadline, then minimizes purchase and freight cost. Unfilled demand is visible. A missing price remains unknown.
6. **Save for review.** The server recalculates and verifies the preview hash. A stale preview is rejected. Repeating the same submission returns the saved incident. Copy its UUID to reopen it through **Incidents → Track an existing incident** or `/?incident=<UUID>`.
7. **Approve the simulation.** Open **Approvals → Incident decisions → Review incident** and enter the reviewer key. An incomplete calculation cannot be approved. After approval, the report shows the selected supplier and a new, unsent response. The original intake draft stays available in the structured report. **Copy draft** copies the body only.

### Expected results with the reference data

| Arrival used in the email | Days late | Additional shortage | Gross exposure |
| --- | ---: | ---: | ---: |
| 29 Dec 2026 | 1 | 0 kg | ₹0 |
| 1 Jan 2027 | 4 | 210 kg | ₹42,000 |
| 4 Jan 2027 | 7 | 210 kg | ₹45,000 |

For the original four-day delay, six eligible quotes were compared. **Orvenon Metalworks Private Limited (`SUP-0344`)** could supply all 210 kg by 24 December, ahead of the 30 December production need. Quote 4360 revision 2 was valid on the simulated review date only.

| Financial measure | Amount | Interpretation |
| --- | ---: | --- |
| Gross exposure | ₹42,000.00 | Modeled cost before mitigation |
| Landed spend | ₹16,930.01 | ₹16,386.30 purchase + ₹543.71 freight |
| Additional modeled costs | ₹1,256.04 | ₹1,219.64 residual risk + ₹21.84 financing + ₹14.56 storage |
| Total mitigation cost | ₹18,186.05 | Includes the landed spend |
| Estimated savings | ₹23,813.95 | Gross exposure less mitigation cost, approximately 56.70% |
| Potential supplier charge | ₹1,050.00 | Separate contractual estimate, excluded from savings |

The final report shows modeled cost and savings only when the dated supplier allocation and financial scenario reconcile. A changed scenario can therefore display **Unavailable**. Approval records a local decision. It does not prove fulfillment or realized savings.

### Other workflows

- **What-if** uses an independent synthetic case. A supplier email estimates 23 January 2032. A port authority PDF confirms 26 January. Source authority resolves the conflict. The combined case has a ₹4,35,000 penalty and ₹10,000 backup spend. Change supplier eligibility or delay assumptions to compare coverage and cost.
- **Contracts and linked receipts** use the PO-linked ERP fixtures. ALPHA (`PO-000017`), BETA (`PO-000011`) and GAMMA (`PO-000014`) exercise different agreement rules. The original notice API also supports CSV-backed supplier and product matching.
- **Dataset Evaluation** compares 1,500 prepared supplier scenarios against the [reference results](SupplyGuard_Alternate_Suppliers/evaluation_results/summary.json). The selector matched 325 single-supplier cases, 598 splits and 577 cases without a complete on-time plan. This measures agreement with synthetic answers for that benchmark only.
- **Gmail and ChatGPT** are optional, separate handoff workflows. The local draft generator uses a deterministic template. It does not invoke ChatGPT, create a Gmail draft or send a message. Leave the external workflow URLs and handoff credentials unset for the offline demo. See [project structure and service boundaries](docs/PROJECT_STRUCTURE.md).

### Optional sample approval queue

The bundled [agreement PDFs](database/fixtures/erp_agreements/contracts) have three receipt examples. The reference penalties are ₹6,00,000 for ALPHA, ₹86,041.49 for BETA and ₹4,35,000 for GAMMA. To stage these fictional replies, set a separate random `SUPPLYGUARD_CHAT_HANDOFF_API_KEY` in the environment inherited by both the server and the seeding command. Keep it distinct from `APPROVAL_API_KEY`. With the server running, use `python -m backend.sourcing_demo.scripts.seed_msa_samples --url http://127.0.0.1:8794` in the configured environment. **Approve sample reply** records a local decision with no mail transport.

The conventional incident workflow defaults to human review when exposure exceeds ₹8,50,000 or confidence falls below 0.85. The settings are `HITL_EXPOSURE_THRESHOLD` and `HITL_CONFIDENCE_THRESHOLD`. Additional evidence rules can require review. Fresh synthetic screens always enter review when saved, even below the monetary threshold.

## Dataset engineering

The pipeline links suppliers, production sites, materials, orders, agreements, disruptions and dated decisions. An order can have several decision versions. Follow `HIST-058219` → `INC-HIST-058219/1` → `INC-HIST-058219/2` to distinguish evidence available at intake from later quotations. Monetary columns in offline tables generally use **integer paise**. Divide by 100 for rupees. A rate of 100 basis points equals 1%.

| Phase | Main records and relationships | Guide |
| --- | --- | --- |
| 1 · Supplier pilot | Scenario and offer inputs, historical receipts and supplier performance. This is a separate experiment. Phase 2 builds its own ledger. | [Pilot](docs/PROJECT_STRUCTURE.md#offline-synthetic-supplier-pilot) |
| 2 · Supplier network | Supplier master, ownership, real city references, synthetic facilities, material capabilities, routes, upstream dependencies, financial statements and purchase history | [Phase 2](docs/PHASE2.md) |
| 3 · Manufacturing | Buyer plants, products, production jobs, components, consumption, incoming stock, safety levels and daily shortages | [Phase 3](docs/PHASE3.md) |
| 4 · Agreements | Versioned supplier and customer contracts, PDF sections, amendments, grace periods, charge formulas and caps | [Phase 4](docs/PHASE4.md) |
| 5 · Disruptions | Affected orders, disruption events, contacts, reporting authority, escalation, generated email threads, arrival revisions and their inventory effects | [Phase 5](docs/PHASE5.md) |
| 6 · Sourcing | Incremental demand, qualified sites, production capacity, inventory lots, RFQs, revised quotes and feasible allocations | [Phase 6](docs/PHASE6.md) |
| 7 · Financial assessment | Idle costs, customer liabilities, supplier recovery potential, financing, residual risk and plan comparisons | [Phase 7](docs/PHASE7.md) |
| 8 · Decision history | Policy eligibility, alternatives, authorization limits, reviewer choices and simulated execution history | [Phase 8](docs/PHASE8.md) |
| 9 · Knowledge retrieval | Dated evidence, agreement passages, embeddings, citations and reference questions | [Phase 9](docs/PHASE9.md) |
| 10 · Workflow replay | Request routing, evidence packages, verification, drafts, approval states and regression cases | [Phase 10](docs/PHASE10.md) |
| 11 · Prediction | Six training and evaluation batches, model registry, stress tests and decision-time predictions | [Phase 11](docs/RISK_EXPLORER.md) |
| 12–14 · Application and evaluation | Publish the snapshot, connect FastAPI and the dashboard, test review permissions, evidence and browser behavior | [Operations](docs/RISK_EXPLORER.md) |
| 15 · Deployment | Docker packaging and local SQLite restart checks. Hosted deployment and production persistence verification remain deferred. | [Deployment checks](docs/RISK_EXPLORER.md#deployment-checks) |

### Retrieval and evidence

Phase 9 splits documents at natural boundaries such as contract sections, amendments and messages. Passages retain source, page, parent section and effective dates. Each fits within 512 tokens. BGE small English v1.5 runs through ONNX Runtime and produces normalized **384-dimensional** vectors. FAISS `IndexFlatIP` uses inner products for cosine ranking. SQLite stores passage text, relationships and full-text search data. Exact monetary values come from structured fields. The dashboard’s packaged keyword lookup and the offline vector search have different entry points.

## Build the complete local project

Start from a **fresh clone** with the virtual environment from Quick start. Stop Uvicorn first. Run each block in order in the same PowerShell session from the repository root. Allow several GB for generated SQLite databases, PDF files, model downloads, exports and temporary build copies. Initial geography and embedding setup needs internet access. Once inputs are cached, the analysis runs locally.

### 1. Install offline dependencies

`requirements.txt` covers the web app. These additional packages cover geography, PDF generation, optimization, vector retrieval and ML. The pinned versions reflect the recorded local environment. Some packages require platform-specific binary wheels.

```powershell
$ErrorActionPreference = 'Stop'
$py = (Resolve-Path .venv/Scripts/python.exe).Path
function Invoke-SupplyGuardPython {
    & $py @args
    if ($LASTEXITCODE -ne 0) { throw "SupplyGuard command failed: $args" }
}
Invoke-SupplyGuardPython -m pip install pyshp==2.3.1 tzdata==2026.2 reportlab pymupdf
Invoke-SupplyGuardPython -m pip install numpy==2.4.6 scipy==1.18.0 pandas==2.3.3 scikit-learn==1.9.0 joblib==1.5.3 threadpoolctl==3.5.0
Invoke-SupplyGuardPython -m pip install packaging onnxruntime==1.32.0
New-Item -ItemType Directory -Force .runtime/phase9 | Out-Null
Invoke-SupplyGuardPython -m pip install --target .runtime/phase9 --no-deps faiss-cpu==1.16.1 tokenizers==0.22.2
Invoke-SupplyGuardPython -m pip check
```

### 2. Generate the supplier, production and decision datasets

```powershell
$scripts = 'backend/sourcing_demo/scripts'
Invoke-SupplyGuardPython "$scripts/supplier_pilot.py"
Invoke-SupplyGuardPython "$scripts/supplier_master.py"
Invoke-SupplyGuardPython "$scripts/phase2.py"
Invoke-SupplyGuardPython "$scripts/phase3.py"
Invoke-SupplyGuardPython "$scripts/validate_phase3.py"
foreach ($phase in 4,5) {
    Invoke-SupplyGuardPython "$scripts/phase$phase.py"
    Invoke-SupplyGuardPython "$scripts/phase$phase.py" --verify
}
Invoke-SupplyGuardPython "$scripts/supplier_contacts.py"
Invoke-SupplyGuardPython "$scripts/incident_pipeline.py"
Invoke-SupplyGuardPython "$scripts/incident_pipeline.py" --verify
foreach ($phase in 6,7,8) {
    Invoke-SupplyGuardPython "$scripts/phase$phase.py"
    Invoke-SupplyGuardPython "$scripts/phase$phase.py" --verify
}
```

The geographic build caches GeoNames and Natural Earth inputs under `outputs/geography/sources/`. See the [geographic reference notes](docs/PHASE2.md#geographic-references) for attribution and reproducibility. Keep each upstream database with its validation manifest. Phase 5 also requires the separate contacts and incident intelligence builds.

### 3. Prepare retrieval and workflow replay

```powershell
$model = 'https://huggingface.co/BAAI/bge-small-en-v1.5/resolve/5c38ec7c405ec4b44b94cc5a9bb96e735b38267a'
curl.exe -fsSL "$model/tokenizer.json" -o .runtime/phase9/tokenizer.json
if ($LASTEXITCODE) { throw 'Tokenizer download failed' }
curl.exe -fsSL "$model/onnx/model.onnx" -o .runtime/phase9/model.onnx
if ($LASTEXITCODE) { throw 'Embedding model download failed' }
foreach ($phase in 9,10) {
    Invoke-SupplyGuardPython "$scripts/phase$phase.py"
    Invoke-SupplyGuardPython "$scripts/phase$phase.py" --verify
}
Invoke-SupplyGuardPython "$scripts/phase9.py" --search INC-HIST-006423/1 "Which penalties apply to late delivery?"
Invoke-SupplyGuardPython "$scripts/phase10.py" --replay M309515
```

The encoder checks both downloaded files against the hashes in [phase9.py](backend/sourcing_demo/scripts/phase9.py). The example email replay should return `REQUEST_QUOTES` and `REVIEW` for the first assessment. The backup recommendation belongs to the subsequent revision.

### 4. Train, validate and publish the dashboard snapshot

```powershell
# Fresh Phase 11 build only
foreach ($batch in 1..6) {
    Invoke-SupplyGuardPython -m backend.sourcing_demo.scripts.phase11 --batch $batch
}
Invoke-SupplyGuardPython -m backend.sourcing_demo.scripts.phase11 --verify
Invoke-SupplyGuardPython -m backend.sourcing_demo.scripts.phase11 --predict HIST-058219
Invoke-SupplyGuardPython -m backend.sourcing_demo.scripts.publish_snapshot
```

Batch 1 creates tables. Batches 2–6 validate their predecessors. On interruption, resume at the first unfinished batch. For a completed build, start at `--verify`. Publishing rewrites the tracked `data/intelligence.zip` from local validated outputs. Review any Git changes before committing it. Load only trusted local Joblib artifacts.

### 5. Start the full application

```powershell
New-Item -ItemType Directory -Force outputs/local | Out-Null
$env:DATABASE_PATH = "$PWD/outputs/local/supplyguard.sqlite"
$env:APPROVAL_API_KEY = & $py -c "import secrets; print(secrets.token_urlsafe(32))"
Set-Clipboard -Value $env:APPROVAL_API_KEY
& $py -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8794
```

Return to the [HIST-058219 walkthrough](#walk-through-hist-058219). The app uses the generated SQLite sources for recalculation and caches the decision archive for browsing. Restart the app after replacing the archive.

## Machine learning and evaluation

[Phase 11](backend/sourcing_demo/scripts/phase11.py) builds **13 artifacts across eight model families**. The reference run linked 59,915 orders and 8,400 financial records. It used training data through 2025, validation in January–March 2026, calibration in April–June, testing in July–December and available 2027 outcomes for stress testing. The pipeline excludes observations whose outcomes cross the relevant split boundary. Financial targets are grouped by the release date of the next statement.

| Model | Prediction and inputs | Selected estimator | Synthetic test result |
| --- | --- | --- | --- |
| M1 | Late delivery from prior receipts, order size, route, financial ratios and terms | Logistic regression | Brier 0.1342 on 9,699 orders. Constant baseline 0.1347 |
| M1_text | Late delivery with additional counts and lengths of previous supplier messages | Histogram gradient boosting classifier | Brier 0.1240. Experimental offline comparison |
| M2 | Days late, conditional on a late delivery | Histogram gradient boosting regressor | Mean absolute error 2.26 days. Retain the simpler 2.24-day-error baseline |
| M3 × 3 | Demand over 7, 14 and 30 days from consumption history | Histogram gradient boosting regressors | Weighted absolute percentage error 29.65%, 21.55%, 20.73% |
| M4 × 3 | Probability backlog exceeds released stock within 7, 14 or 30 days | Histogram gradient boosting classifiers | Brier 0.00033, 0.00064, 0.00352. Strongly influenced by simulator rules |
| M5 | Negative operating cash flow in the next statement | Histogram gradient boosting classifier | Brier 0.0679 on 1,400 observations. This measures financial pressure only |
| M6 | Material-related stall on the planned job day | Logistic regression | Brier 0.00374 on 2,573 jobs |
| M7 | On-time backup plan from price, lead-time slack and stock share | Logistic regression | Brier 0.1752 versus 0.1692 baseline. Only 28 plans, so retain baseline |
| M8 | Unusual price, quantity and lead time | Isolation Forest | Review threshold at the training 99th percentile. No labeled accuracy estimate |

Lower Brier scores mean smaller squared probability errors. A Brier score is not an accuracy percentage. Demand errors aggregate multiple material units. Compare the same forecast horizon and population. The archive displays dated predictions. Changing an ETA recalculates the operational impact without retraining the models. Contract charges use explicit rules, and sourcing uses constrained optimization.

See `evaluation/reports/phase11/registry.csv`, `scores.csv`, `stress_tests.csv`, `calibration.csv` and `pending.csv` after training. The results describe synthetic behavior. Verified default, realized loss and measured downtime labels are unavailable.

## Folder structure

```text
Saviours/
├── README.md
├── requirements.txt                 Web application dependencies
├── .env.example                     Configuration variable names
├── Dockerfile                       Dashboard image
├── app/                             Compatibility entry point
├── backend/
│   ├── app/
│   │   ├── main.py                  FastAPI application and service startup
│   │   ├── config.py, db.py          Configuration, SQLite storage and approval transactions
│   │   ├── linked_disruptions.py     PO-linked incident intake
│   │   ├── intelligence.py           Archive, fresh impact calculation and review submission
│   │   ├── quote_review.py           Dated quote checks and allocation
│   │   ├── mitigation.py             Post-approval cost reconciliation and unsent draft
│   │   └── email_approvals.py        Separate email review routes
│   └── sourcing_demo/
│       ├── backend/                  Email assessment, contracts and what-if services
│       └── scripts/                  Data generators, validation, ML and snapshot publishing
├── frontend/
│   ├── railway/                      Main dashboard, incident tracking, approvals and explorer
│   └── what_if/                      Scenario comparison interface
├── data/                             Decision archive, CSV samples and what-if inputs
├── database/
│   ├── fixtures/erp_agreements/       PO reference and agreement PDFs
│   └── schema/                       Dashboard and offline SQL definitions
├── SupplyGuard_Alternate_Suppliers/   Synthetic benchmark inputs and evaluation results
├── sourcing_demo/scripts/             Compatibility script for sample replies
├── docs/                             Phase guides and operations
├── tests/                            Python, Node and release checks
├── .runtime/phase9/                   Local embedding model and vector dependencies*
├── outputs/                          Generated snapshots, exports and validation manifests*
├── models/artifacts/phase11/          Trained model bundles*
└── evaluation/reports/phase11/        ML evaluation tables*
```

\* Generated locally. The configured incident database is separate from the offline training snapshots. See [PROJECT_STRUCTURE.md](docs/PROJECT_STRUCTURE.md) for module relationships and [RISK_EXPLORER.md](docs/RISK_EXPLORER.md) for the detailed runbook.

## API quick reference

| Method | Route | Purpose |
| --- | --- | --- |
| GET | `/health` | Check application and database readiness |
| GET | `/api/intelligence?q=HIST-058219` | Search the synthetic archive |
| GET | `/api/intelligence/{po}?revision=1&question=contract` | Fetch a revision and cited evidence |
| POST | `/api/intelligence/{po}/screen?arrival=2027-01-01&compare_quotes=true` | Recalculate stock, charges and dated quote coverage |
| POST | `/api/intelligence/{po}/review?arrival=…&preview=…` | Verify the preview hash and save a pending assessment |
| POST | `/api/v1/incidents/ingest` or `/api/v1/incidents/ingest-linked` | Submit a conventional or PO-linked notice with an `Idempotency-Key` |
| GET | `/api/v1/incidents/{incident_id}` | Read a saved report by UUID |
| POST | `/api/v1/incidents/lookup` | Read tracked IDs in one request |
| GET | `/api/v1/incidents/{incident_id}/backup-options` | Compare plans on eligible conventional incidents |
| POST | `/api/v1/incidents/{incident_id}/approve` | Record a reviewer decision using `X-API-Key` |
| GET | `/api/v1/evaluation/summary` | Inspect the alternate supplier benchmark |

Try this in a second PowerShell window while the server is running. The first request works with the bundled archive. The second needs the expanded datasets. Neither saves a decision.

```powershell
$base = 'http://127.0.0.1:8794'
Invoke-RestMethod "$base/api/intelligence/HIST-058219?revision=1&question=contract"
$preview = Invoke-RestMethod -Method Post "$base/api/intelligence/HIST-058219/screen?arrival=2027-01-01&compare_quotes=true"
$preview.quote_review.allocations | Format-Table sid, legal_name, units, usable, landed_paise
```

## Tests and troubleshooting

From a second terminal in the repository root, run these against the local app. Use a disposable local database for tests. The Edge test saves a synthetic report.

```powershell
$py = (Resolve-Path .venv/Scripts/python.exe).Path
& $py tests/check_release.py
& $py -m unittest discover -s tests -p test_intelligence.py -v
# Full suite after the dataset build
& $py -m unittest discover -s tests -v
```

For the browser checks, install Node.js with npm and Microsoft Edge. Keep the server running on port 8794 with the complete datasets available.

```powershell
npm install --prefix outputs/phase11/browser playwright-core --no-save --ignore-scripts
$env:NODE_PATH = "$PWD/outputs/phase11/browser/node_modules"
node --test tests/test_risk_browser.cjs tests/test_evaluation_ui.cjs
```

To verify persistence, save an incident and run `python tests/check_release.py --incident <UUID>` in the active environment. Record the printed digest. Restart with the same database and repeat with `--expected <digest>`. An approval legitimately changes the report, so compare the same review state.

| Symptom | What to check |
| --- | --- |
| Dashboard opens but fresh screening is unavailable | Build the Phase 2–5 snapshots, including contacts and incident intelligence. Complete Phases 6–10 for sourcing and matched financial evidence. |
| Missing solver or no verified price | Check SciPy in the server environment and the Phase 6 database. A valid quote must also meet the date and eligibility rules. |
| Phase 9 reports a model mismatch | Verify the pinned downloads and hashes in [phase9.py](backend/sourcing_demo/scripts/phase9.py). A downloaded HTML error page will fail validation. |
| Phase 11 reports an existing table or a source mismatch | Check the last committed batch and upstream hashes. Resume only from a compatible checkpoint. Preserve existing artifacts before any rebuild. |
| Approval returns 401, 409 or 503 | Check the reviewer key, saved status and preview freshness. Start the server with the key configured. |
| An incident disappears from a different browser | Track the full UUID against the original database. The browser stores tracked IDs while SQLite holds the reports. |
| Only some tests run | Check the skip reasons. Offline models, the solver and compiled datasets are optional for browsing and required for their respective tests. |
