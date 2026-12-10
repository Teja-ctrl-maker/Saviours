# Project structure

| Path | Purpose |
| --- | --- |
| `app/main.py` | FastAPI entry point for the dashboard, incidents, approvals, and benchmark results. |
| `app/db.py` | Creates the SQLite tables and reads or writes incident reports. |
| `app/services.py` | Matches notices to POs, calculates penalties, selects backup offers, and generates reports. |
| `app/schemas.py` and `app/config.py` | Define request fields, approval thresholds, and the database location. |
| `app/email_approvals.py` | Serves the approval queue, review actions, and ChatGPT handoff through the website. |
| `app/linked_disruptions.py` | Validates the PO-linked form, runs the ERP assessment, and saves the cited result. |
| `app/sample_replies.py` | Queues fictional receipt previews and records exact-text approval. |
| `app/what_if_demo.py` | Routes dashboard requests to the synthetic sourcing simulation. |
| `static/` | Dashboard markup, browser incident tracking, and approval controls. |
| `data/` | Simulated purchase orders, ERP backup offers, and a demonstration contract. |
| `sourcing_demo/site.py` | Initializes the What-if fixture and temporary ERP reference and serves its frontend. |
| `sourcing_demo/linked_erp.py` | Builds the default read-only ERP reference from the published synthetic records. |
| `sourcing_demo/backend/` | Validates and analyzes synthetic incidents and compares alternate sourcing decisions. |
| `sourcing_demo/backend/email_api.py` | Builds the authenticated email workflow API for the website. |
| `sourcing_demo/backend/email_workflow.py` and `supplier_reply.py` | Persist the review checkpoints and write case-specific replies from cited evidence. |
| `sourcing_demo/backend/gmail_delivery.py` and `gmail_transport.py` | Bind approval to exact message text, claim delivery once, and record the Gmail receipt. |
| `sourcing_demo/scripts/` | ERP lookup, penalty calculation, and backup quote selection used by the email workflow. |
| `sourcing_demo/data/` | Disruption evidence, contracts, and the simulation database schema. |
| `sourcing_demo/frontend/` | Interactive sourcing dashboard. |
| `SupplyGuard_Alternate_Suppliers/` | Prepared synthetic inputs and results read by Dataset Evaluation. |
| `Dockerfile` and `requirements.txt` | Container entry point and Python runtime dependencies. |

Run `python -m uvicorn app.main:app` from the repository root. The default local incident database is `supplyguard.db`. Set `DATABASE_PATH` to store it elsewhere.

## Supplier email approval

The website key protects `GET /api/v1/approval-email/queue`, `GET /api/v1/approval-email/{run_id}`, and `POST /api/v1/approval-email/{run_id}/approve-chat`. Approval submits the preview's `plan_hash`, so revising a draft invalidates the older preview.

The chat operator uses `X-Handoff-Key` for `POST /api/v1/approval-email/chat/{run_id}/{action}`. The supported actions are `start`, `prepare`, `claim`, and `receipt`. `historical-clarification` is available for a historical replay paused solely on incomplete financial evidence. The claim and receipt include the approved plan hash. A receipt must match the approved original Gmail thread.

The queue combines pending Gmail deliveries and pending sample previews. The `sourcing_demo/data/erp_agreements/` directory contains the generated MSAs and three reusable test replies. Run `python -m sourcing_demo.scripts.seed_msa_samples` to queue them. Supply a different ERP reference through the configuration in the [README](../README.md#approvals-and-gmail). The workflow database and Gmail access are deployment-specific.
