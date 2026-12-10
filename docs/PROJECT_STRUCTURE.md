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
