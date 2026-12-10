# SupplyGuard V3

SupplyGuard is a supply-chain disruption review app. It extracts the supplier, product, and reported delay from a notice, matches open purchase orders (POs), calculates contract penalties, and looks for a backup supplier that can meet the deadline. The dashboard shows the recommendation, its supporting evidence, and whether a reviewer needs to approve it.

The public release contains a fictional procurement fixture, a synthetic **What-if** demo, and a prepared alternate-supplier benchmark. Use sample data on the hosted dashboard. The main workflow creates a mitigation report for human review, while purchase decisions remain with the buyer.

**[Open the live SupplyGuard V3 dashboard on Railway](https://saviours-private-production.up.railway.app/)** · [Service health](https://saviours-private-production.up.railway.app/health)

## What you can do

| Dashboard area | Input | Output |
| --- | --- | --- |
| **New disruption** | Pasted supplier email or other notice text, source metadata, and a backup delivery deadline | Affected POs, contract citation, penalty estimate, backup allocation, and review status |
| **Incidents** | A previously tracked incident or its full ID | The saved analysis and current status from SQLite |
| **Approvals** | A paused incident, a supplier plan, and a reviewer key | A completed incident with the approved allocation and updated costs |
| **What-if** | A bundled synthetic incident, delay assumptions, approved suppliers, and cost preferences | On-time coverage, supplier allocation, cost, and remaining shortage across scenarios |
| **Dataset Evaluation** | A search, outcome filter, or PO ID | Precomputed supplier benchmark results and the offers behind each scenario |

## Run locally

With Git and Python 3.12 installed, run these commands in PowerShell.

```powershell
git clone https://github.com/Teja-ctrl-maker/Saviours.git
cd Saviours
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m uvicorn app.main:app --port 8000
```

Open the [dashboard](http://127.0.0.1:8000/), [API reference](http://127.0.0.1:8000/docs), or [health endpoint](http://127.0.0.1:8000/health).

### Docker

Run these commands from the `Saviours` directory to keep incident data on a named Docker volume.

```powershell
docker build -t supplyguard-v3 .
docker volume create supplyguard-data
docker run --rm -p 127.0.0.1:8000:8080 --mount source=supplyguard-data,target=/data -e DATABASE_PATH=/data/supplyguard.db supplyguard-v3
```

## Try the sample incident

1. Open **New disruption**. The form already contains a seven-day delay for `SUP-B` and `PRD-001`, with a 16-day backup deadline.
2. Select **Analyze disruption**. The sample matches four open POs, including `PO-0001`, and recommends 1,311 units from `SUP-E` and 139 from `SUP-G`.
3. Open **Incidents** to review the saved report. To retrieve it in another browser, enter its full ID under **Track an existing incident**.

The sample has a ₹79,500 penalty estimate for the original order path and a ₹3,65,280 total backup purchase cost. The backup costs less than the original orders, so its incremental cost and the report's total exposure are both ₹0. The report still pauses for approval because its confidence is 0.78, below the default threshold of 0.85.

## How incident analysis works

The HTML and JavaScript dashboard calls FastAPI over HTTP. Python handles notice extraction, purchase-order matching, sourcing, and contract arithmetic. The app reads the demo purchase orders and supplier offers from CSV files and stores incidents, submission keys, and audit events in SQLite.

```mermaid
flowchart TD
    A[Pasted notice and optional supporting source] --> B[FastAPI validates the submission]
    B --> C[Extract supplier, product and delay]
    C --> D[Match open purchase orders]
    D --> E[Calculate contract penalties]
    D --> F[Compare eligible backup offers]
    E --> G[Build mitigation report]
    F --> G
    G --> H{Exposure or confidence triggers review?}
    H -->|Yes| I[Save paused incident to SQLite]
    H -->|No| J[Save completed incident to SQLite]
    I -->|Reviewer approves| J
```

1. **Accept and identify the submission.** The incident API requires an `Idempotency-Key`. Resubmitting the same key returns the stored report when available. Use a new key for a new incident.
2. **Resolve the notice.** The parser extracts the supplier ID, product ID, and delay in days. Complete sources are ranked `OFFICIAL`, `ERP`, `SUPPLIER`, then `UNVERIFIED`, with newer dates breaking ties. Disagreement between sources is reported and lowers the confidence assigned to an authoritative source. Confidence is a rule-based score used for routing reviews.
3. **Match POs and calculate penalties.** The app matches open orders by supplier and product. It applies the demonstration contract's daily rate, grace period, and penalty cap with Python `Decimal`, then includes the cited clause in the report.
4. **Compare backup offers.** The dashboard uses the matching product's alternate offers with available stock and lead times within the entered deadline. The selector compares full-quantity plans using one supplier or a split across two suppliers. If demand cannot be fully covered, the dashboard recommends keeping the original order for review.
5. **Build the report and decide whether to pause.** The report exposes the original order penalty, the gross backup purchase cost when available, the additional cost of switching, and the total exposure used for review. For a feasible switch, the main dashboard uses the incremental backup cost, floored at zero, as total exposure. With no feasible backup, it uses the original order penalty estimate. Missing supplier, product, or delay evidence yields a `FAILED` report with an explanation.

The text parser uses explicit fields and formatting patterns. For the main dashboard, paste the text extracted from a PDF into the notice field. The bundled What-if scenario demonstrates analysis of a synthetic PDF alongside a text notice.

### What-if sourcing

Open [What-if](http://127.0.0.1:8000/what-if-demo/) with the local app running. The demo creates a temporary SQLite reference from its bundled synthetic fixture. It uses the saved baseline to compare changes such as a delayed backup shipment, a different set of approved suppliers, or a change in the premium you are willing to pay for an established supplier.

The recommendation preserves the best achievable baseline coverage and minimizes the worst on-time shortage across the scenario set. For plans with the same coverage, it calculates the least cost and applies the configured budget for favoring stronger supplier relationships. The dashboard displays the committed landed cost, on-time units, and worst-case unfilled units so the consequences of a delay remain visible.

## Alternate-supplier benchmark

The benchmark pack contains **1,500 PO scenarios**, **18,989 offer rows**, and **1,500 expected plans** joined using `scenario_id`. Its three profiles contain 500 cases each and cover early warning, constrained stock, and urgent alerts. Offer observations, stock holds, plant coverage, freight, receipts, and arrival commitments are simulated for the exercise. Each scenario is evaluated independently of the other cases' supplier capacity.

For each scenario, the reference selector checks material, plant, currency, supplier, confirmation, available units, quote and hold validity, and arrival by the original PO deadline. It then evaluates one- and two-supplier allocations for the remaining demand and minimizes landed cost using integer paise. Each selected offer contributes its unit price multiplied by allocated quantity plus its fixed freight. If complete on-time coverage is impossible, the result reports `NO_ON_TIME_PLAN` and the remaining shortage under the two-supplier limit.

| Prepared benchmark result | Count |
| --- | ---: |
| Exact matches against the expected plans | 1,500 of 1,500 |
| `SINGLE_SUPPLIER` | 325 |
| `TWO_SUPPLIER_SPLIT` | 598 |
| `NO_ON_TIME_PLAN` | 577 |

Exact match compares plan status, supplier and quote allocations, landed cost, full arrival date, and unfilled units. The score describes this selector's agreement with the supplied synthetic answer key. Notice extraction, contract interpretation, and real-world supplier performance require their own validation.

Open **Dataset Evaluation** and search for `PO-000004` to inspect a split, `PO-000064` for a single supplier, or `PO-000022` for a shortfall. The public dashboard reads its saved [summary](SupplyGuard_Alternate_Suppliers/evaluation_results/summary.json) and [case comparisons](SupplyGuard_Alternate_Suppliers/evaluation_results/all_results.csv). The public package includes the prepared inputs and results for inspection. Regeneration uses a separate evaluation workflow and original ERP inputs.

## API quick reference

| Method | Route | Purpose |
| --- | --- | --- |
| `GET` | `/health` | Check application readiness and the SQLite storage mode |
| `POST` | `/api/v1/incidents/ingest` | Analyze a notice with an `Idempotency-Key` header |
| `GET` | `/api/v1/incidents/{incident_id}` | Read a saved report by ID |
| `POST` | `/api/v1/incidents/lookup` | Read tracked reports using a JSON array in `incident_ids` |
| `GET` | `/api/v1/incidents/{incident_id}/backup-options` | List feasible backup plans and the recommended plan ID for a paused incident |
| `POST` | `/api/v1/incidents/{incident_id}/approve` | Complete a paused incident with a valid `X-API-Key` and an optional `backup_plan_id` |
| `GET` | `/api/v1/evaluation/summary` | Read the benchmark summary and dataset manifest |
| `GET` | `/api/v1/evaluation/scenarios` | Search with `q`, filter by `status`, and navigate with `limit` and `offset` |
| `GET` | `/api/v1/evaluation/scenarios/{po_id}` | View the source scenario, its offers, and the expected plan |

With the app running locally, submit the sample and retrieve its saved report from a second PowerShell window.

```powershell
$baseUrl = 'http://127.0.0.1:8000'
$notice = @{
    notice_text = 'Supplier SUP-B reports product PRD-001 delayed by 7 days due to port disruption.'
    source_name = 'supplier_notice.txt'
    source_type = 'UNVERIFIED'
    source_date = '2026-12-10'
    required_delivery_days = 16
} | ConvertTo-Json

$report = Invoke-RestMethod -Method Post -Uri "$baseUrl/api/v1/incidents/ingest" `
    -Headers @{ 'Idempotency-Key' = ([guid]::NewGuid().ToString()) } `
    -ContentType 'application/json' -Body $notice

Invoke-RestMethod -Uri "$baseUrl/api/v1/incidents/$($report.incident_id)"
```

## Database and Railway deployment

The backend creates the incident tables on startup. Local runs use `supplyguard.db` by default. The browser tracks incident IDs, and SQLite stores the reports and approval status. What-if uses temporary SQLite files initialized from the synthetic fixture at each startup.

1. Deploy from the root `Dockerfile`. The container listens on Railway's `PORT`.
2. Attach a volume at a separate path such as `/data` and configure `/health` as the Railway health check. The app uses `RAILWAY_VOLUME_MOUNT_PATH` to put `supplyguard.db` on the volume. If you set `DATABASE_PATH`, keep it inside that mount.
3. Confirm that `/health` reports `database: ready` and `storage: railway_volume`. Create a sample incident, redeploy, and reopen the same incident ID to check persistence.

See the Railway guides for [volumes](https://docs.railway.com/volumes) and [health checks](https://docs.railway.com/deployments/healthchecks).

## Approvals and Gmail

By default, incidents pause when exposure exceeds ₹8,50,000 or confidence falls below 0.85. Configure those values with `HITL_EXPOSURE_THRESHOLD` and `HITL_CONFIDENCE_THRESHOLD`.

Approval requires `APPROVAL_API_KEY`. For local development, copy [`.env.example`](.env.example) to `.env`, set the key, and add `--env-file .env` to the Uvicorn command. On Railway, set it as a service variable. Use the key in the dashboard's **Approvals** panel or as the `X-API-Key` request header.

Open **Approvals → Review incident** and choose a **Backup supplier plan**. Each feasible option shows suppliers, quantities, total backup purchase cost, and lead time. The cheapest plan is selected initially. Changing the plan previews the new exposure. **Approve selected plan** saves the chosen allocation and costs in the incident. If the simulated ERP offers cannot cover the full quantity by the deadline, the reviewer can approve keeping the original order. The API accepts `keep-original` for that case.

In **Approvals**, enter the key and select **Unlock queue**. Choose **Review reply** to see the full supplier message. Gmail previews include the sender and recipient. **Approve for AI** authorizes only the version on screen. Once approved, the reply leaves the pending queue. The workflow shows the delivery receipt when the connected chat records it.

Supplier drafts answer supported questions about dates, quantities, receipts, and other order details before asking for missing evidence. The draft uses the cited notice and the verified PO facts. Unsupported questions prompt a clarification.

The built-in email workflow uses the bundled synthetic PO reference by default. Override it with `SUPPLYGUARD_EMAIL_REFERENCE_DB_PATH` and set `SUPPLYGUARD_EMAIL_AGREEMENTS_DIR` for a different set of agreements. The email workflow stores approvals in `supplyguard_email_workflow.sqlite` beside the dashboard database. For a separate email workflow service, set `SUPPLYGUARD_EMAIL_WORKFLOW_API_URL` and `SUPPLYGUARD_EMAIL_WORKFLOW_API_KEY`. A fresh clone starts without a mailbox or pending replies.

Set a separate, random `SUPPLYGUARD_CHAT_HANDOFF_API_KEY` server-side for the configured chat operator. The operator uses it to prepare verified Gmail previews and record receipts. The reviewer's approval key stays in the website flow. The chat confirms that the approved text and original thread match the Gmail draft before sending. A reply can be claimed once, and Google Cloud setup is optional for this handoff. See the [email workflow API](docs/PROJECT_STRUCTURE.md#supplier-email-approval).

### Three sample MSA approvals

Open **New disruption** and choose one of the sample receipts. The page finds the agreement linked to the PO and cites its PDF. The three cases use the generated [ALPHA, BETA, and GAMMA agreements](sourcing_demo/data/erp_agreements/contracts).

| Agreement | PO | Calculated penalty | Backup cost |
| --- | --- | ---: | ---: |
| ALPHA | PO-000017 | ₹6,00,000.00 | ₹0.00 |
| BETA | PO-000011 | ₹86,041.49 | ₹0.00 |
| GAMMA | PO-000014 | ₹4,35,000.00 | ₹0.00 |

With the app running locally and `SUPPLYGUARD_CHAT_HANDOFF_API_KEY` set to the same value in the app and terminal, run `python -m sourcing_demo.scripts.seed_msa_samples`. The command calculates the three cases and places each full reply and its review in **Approvals**. **Approve sample reply** records approval in the local database. Sample replies have no mail transport.

Run `python -m unittest discover -s tests` to verify the sample queue and reply behavior.

## Troubleshooting

| Symptom | Check |
| --- | --- |
| The report has no affected POs | Check the supplier and product IDs against the bundled purchase-order data and confirm the notice includes a delay. |
| The report is absent from this browser's incident list | Enter its full incident ID under **Track an existing incident** to look it up in SQLite. |
| Approval returns `401` or `503` | A `401` means the key was rejected. A `503` on incident approval means the approval key needs configuration. When running locally, restart Uvicorn with `--env-file .env` after setting it. |
| Incidents disappear after a Railway redeploy | Check `/health` for `storage: railway_volume`, then confirm that any `DATABASE_PATH` override points inside the mounted directory. |
| Dataset Evaluation fails to load | Check `/api/v1/evaluation/summary` and confirm the prepared JSON and CSV reports are present in `SupplyGuard_Alternate_Suppliers/evaluation_results/`. |

## Folder structure

```text
Saviours/
├── app/                               FastAPI backend and SQLite incident storage
│   ├── main.py                        API and dashboard entry point
│   ├── db.py                          Database setup and incident queries
│   └── services.py                    Notice analysis, penalties, and backup selection
├── static/                            Dashboard HTML, incident tracking, and approval UI
├── data/                              Simulated purchase orders and backup offers
│   └── contracts/                     Demonstration supplier contract
├── sourcing_demo/                     What-if demo and PO-linked supplier reply workflow
│   ├── site.py                        Demo entry point
│   ├── backend/                       Scenario analysis and supplier-email workflow
│   ├── frontend/sourcing_demo/         What-if dashboard assets
│   ├── scripts/                       ERP, contract, and supplier calculation helpers
│   └── data/
│       ├── contracts/                 Synthetic What-if contract PDFs
│       ├── development/inputs/        Synthetic What-if notice and ERP fixture
│       ├── erp_agreements/            PO-linked agreements and sample replies
│       └── workflow_database/        What-if SQLite schema
├── SupplyGuard_Alternate_Suppliers/   Synthetic supplier benchmark
│   ├── data/alternate_suppliers/      Scenarios, offers, and expected plans
│   └── evaluation_results/           Precomputed results used by Dataset Evaluation
├── docs/                              Project documentation
├── tests/                             Supplier reply and MSA approval tests
├── .env.example                       Configuration template
├── Dockerfile                         Container build and startup
└── requirements.txt                   Python dependencies
```

See [PROJECT_STRUCTURE.md](docs/PROJECT_STRUCTURE.md) for the module map and local database locations.
