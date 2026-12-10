# Project structure

| Path | Purpose |
| --- | --- |
| `app/main.py` | FastAPI entry point for the dashboard, incidents, approvals, and benchmark results. |
| `app/db.py` | Creates the SQLite tables and reads or writes incident reports. |
| `app/services.py` | Matches notices to POs, calculates penalties, selects backup offers, and generates reports. |
| `app/schemas.py` and `app/config.py` | Define request fields, approval thresholds, and the database location. |
| `app/email_approvals.py` | Authenticated adapter for a separately configured email workflow. |
| `app/what_if_demo.py` | Routes dashboard requests to the synthetic sourcing simulation. |
| `static/` | Dashboard markup, browser incident tracking, and approval controls. |
| `data/` | Simulated purchase orders, ERP backup offers, and a demonstration contract. |
| `sourcing_demo/site.py` | Initializes the What-if fixture and temporary ERP reference and serves its frontend. |
| `sourcing_demo/backend/` | Validates and analyzes synthetic incidents and compares alternate sourcing decisions. |
| `sourcing_demo/data/` | Disruption evidence, contracts, and the simulation database schema. |
| `sourcing_demo/frontend/` | Interactive sourcing dashboard. |
| `SupplyGuard_Alternate_Suppliers/` | Prepared synthetic inputs and results read by Dataset Evaluation. |
| `Dockerfile` and `requirements.txt` | Container entry point and Python runtime dependencies. |

Run `python -m uvicorn app.main:app` from the repository root. The default local incident database is `supplyguard.db`. Set `DATABASE_PATH` to store it elsewhere.
