# SupplyGuard V3

SupplyGuard turns supplier disruption notices into incident reports. It matches notices to purchase orders, checks contract penalties, estimates alternate-supplier costs from ERP offers, and pauses cases that need human approval.

The included purchase orders, contracts, ERP offers, and benchmark cases are simulated. Use demonstration notices when trying the app.

## Run locally

With Python 3.12 installed, run these commands from the repository root in PowerShell.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m uvicorn app.main:app --port 8000
```

Open the [dashboard](http://127.0.0.1:8000/) or [API reference](http://127.0.0.1:8000/docs). Choose **New Disruption**, load a sample, and run the analysis. Open **Incidents** to review the saved report or track a report by its full incident ID. Open **What-if** to compare delivery delays, supplier approvals, and budgets on a synthetic scenario.

You can also run the dashboard with Docker and keep incident data on a named volume.

```powershell
docker build -t supplyguard-v3 .
docker volume create supplyguard-data
docker run --rm -p 127.0.0.1:8000:8080 --mount source=supplyguard-data,target=/data -e DATABASE_PATH=/data/supplyguard.db supplyguard-v3
```

## Database and Railway

The backend creates its SQLite tables at startup. The browser keeps track of report IDs and loads report details and approval status from SQLite. The What-if demo creates temporary SQLite files from the included fixture each time the app starts.

Deploy from the root `Dockerfile`. Set the Railway health check to `/health`, attach a volume, and verify that the health response reports `railway_volume` for storage. When Railway supplies the mount path, the app stores the database at `<mount-path>/supplyguard.db` by default. If you set `DATABASE_PATH`, point it inside the volume to retain reports across deployments.

## Approvals and Gmail

Incident approval requires `APPROVAL_API_KEY`. For local development, copy `.env.example` to `.env`, set your key, and add `--env-file .env` to the Uvicorn command. On Railway, set it as a service variable.

Gmail approval connects to a separate SupplyGuard email workflow service. Set `SUPPLYGUARD_EMAIL_WORKFLOW_API_URL` and `SUPPLYGUARD_EMAIL_WORKFLOW_API_KEY` to connect a service you operate. The included approval panel can open workflow runs and request authenticated review actions. A fresh clone starts with an empty incident database and no connected mailbox.

See the [project structure](docs/PROJECT_STRUCTURE.md) for the runtime entry points.
