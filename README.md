# SupplyGuard V3

SupplyGuard is a supply-chain disruption review app. It extracts the supplier, product, and reported delay from a notice, matches open purchase orders (POs), calculates contract penalties, and looks for a backup supplier that can meet the deadline. The dashboard shows the recommendation, its supporting evidence, and whether a reviewer needs to approve it.

The included purchase orders, contracts, ERP offers, and benchmark cases are **simulated**. The main dashboard accepts pasted notice text and uses a deterministic parser. The bundled **What-if** demo includes a synthetic PDF notice and lets you compare supplier delays, approved suppliers, and budgets. **Dataset Evaluation** displays precomputed results for 1,500 synthetic cases.

**[Open the live SupplyGuard V3 dashboard on Railway](https://saviours-private-production.up.railway.app/)** · [Service health](https://saviours-private-production.up.railway.app/health)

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

## Database and Railway deployment

The backend creates the incident tables on startup. Local runs use `supplyguard.db` by default. The browser tracks incident IDs, and SQLite stores the reports and approval status. What-if uses temporary SQLite files initialized from the synthetic fixture at each startup.

1. Deploy from the root `Dockerfile`. The container listens on Railway's `PORT`.
2. Attach a volume at a separate path such as `/data` and configure `/health` as the Railway health check. The app uses `RAILWAY_VOLUME_MOUNT_PATH` to put `supplyguard.db` on the volume. If you set `DATABASE_PATH`, keep it inside that mount.
3. Confirm that `/health` reports `database: ready` and `storage: railway_volume`. Create a sample incident, redeploy, and reopen the same incident ID to check persistence.

See the Railway guides for [volumes](https://docs.railway.com/volumes) and [health checks](https://docs.railway.com/deployments/healthchecks).

## Approvals and Gmail

By default, incidents pause when exposure exceeds ₹8,50,000 or confidence falls below 0.85. Configure those values with `HITL_EXPOSURE_THRESHOLD` and `HITL_CONFIDENCE_THRESHOLD`.

Approval requires `APPROVAL_API_KEY`. For local development, copy [`.env.example`](.env.example) to `.env`, set the key, and add `--env-file .env` to the Uvicorn command. On Railway, set it as a service variable. Use the key in the dashboard's **Approvals** panel or as the `X-API-Key` request header.

Gmail approval connects to a separate SupplyGuard email workflow service. Set `SUPPLYGUARD_EMAIL_WORKFLOW_API_URL` and `SUPPLYGUARD_EMAIL_WORKFLOW_API_KEY` to connect a service you operate. The included approval panel can open workflow runs and request authenticated review actions. A fresh clone starts with an empty incident database and no connected mailbox.

## Folder structure

```text
Saviours/
├── app/                               FastAPI backend and SQLite incident storage
│   ├── main.py                        API and dashboard entry point
│   ├── db.py                          Database setup and incident queries
│   └── services.py                    Notice analysis, penalties, and backup selection
├── static/                            Dashboard HTML and JavaScript
├── data/                              Simulated purchase orders and backup offers
│   └── contracts/                     Demonstration supplier contract
├── sourcing_demo/                     Interactive What-if demo
│   ├── site.py                        Demo entry point
│   ├── backend/                       Scenario analysis and sourcing logic
│   ├── frontend/sourcing_demo/         What-if dashboard assets
│   └── data/                          Demo notices, ERP fixtures, and SQLite schema
├── SupplyGuard_Alternate_Suppliers/   Synthetic supplier benchmark
│   ├── data/alternate_suppliers/      Scenarios, offers, and expected plans
│   └── evaluation_results/           Precomputed results used by Dataset Evaluation
├── docs/                              Project documentation
├── .env.example                       Configuration template
├── Dockerfile                         Container build and startup
└── requirements.txt                   Python dependencies
```

See [PROJECT_STRUCTURE.md](docs/PROJECT_STRUCTURE.md) for the module map.
