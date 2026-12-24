# SupplyGuard risk explorer

## Progress and scope

Phase 11 passed six sequential batches. This mapping describes the implemented work. Phases 12–14 passed local checks for the read-only explorer. Phase 15 passed local restart checks and remains open on Railway.

| Batch | Work |
|---|---|
| 1 A–D | Source hashes, relationship checks, data quality audit, dated order and financial features |
| 2 E–H | Delay probability, conditional delay duration, monthly supplier outlook, shared sites and upstream concentration |
| 3 I–L | Weekly histories, demand forecasts, shortage probabilities, planned job stall |
| 4 M–P | Next cash-flow sign, backup plan reliability, simulated supplier charges, linked exposure reports |
| 5 Q–T | Anomaly review, prior email features, feature importance, order-level explanations |
| 6 U–X | Held-out groups and missing inputs, forecast bias and interval coverage, artifact integrity and replay, evaluation exports |

Phase 2 supplier and route records → Phase 3 manufacturing and inventory → Phase 4 contract rules → Phase 5 disrupted orders and notices → Phase 6 sourcing → Phase 7 finance → Phase 8 decision options → Phase 9 evidence → Phase 10 reports → Phase 11 predictions → scoped synthetic snapshot → FastAPI → Risk explorer.

The pipeline checks upstream hashes and 10,081 version links. Weekly windows also have sampled SQL checks. Model inputs use earlier observations and known terms. Training ends in 2025, validation and calibration use successive quarters of 2026, evaluation uses the second half and stress testing uses available 2027 outcomes. Windows crossing boundaries are purged. Financial labels use the next statement release date. Test comparisons are exploratory. Any promotion needs independent data.

Smaller Brier scores mean better probability estimates. The order model scored 0.1342 versus a constant 0.1347. Earlier email counts improved this to 0.1240 in a separate experiment. Keep the latter offline pending independent validation. Keep median delay and backup baselines. Only 28 backup test plans were available. Forecast errors aggregate different units. Stockouts reflect simulator rules. Negative operating cash flow is a proxy for financial pressure. Defaults, realized losses and downtime hours lack verified labels. The 500-draw charge scenario uses original due dates, a single tranche and line caps without relief. Do not add that estimate to gross exposure.

## Local operation

Use PowerShell from Saviours. Offline work used Python 3.14, scikit-learn 1.9.0, numpy 2.4.6, pandas 2.3.3, joblib 1.5.3 and threadpoolctl 3.5.0 with Phase 2–10 outputs present. Only load trusted local artifacts. Hash checks detect changes but do not authenticate external files.

```powershell
# Fresh build only. Resume at the next uncompleted batch after a failure.
1..6 | ForEach-Object {
  python -m backend.sourcing_demo.scripts.phase11 --batch $_
  if ($LASTEXITCODE) { throw "Failed batch $_" }
}
# Existing build starts here
python -m backend.sourcing_demo.scripts.phase11 --verify
python -m backend.sourcing_demo.scripts.phase11 --predict HIST-058219
python -m unittest discover -s tests -p test_phase11.py
# Stop the application before refreshing its cached archive
python -m backend.sourcing_demo.scripts.publish_snapshot
```

Activate a Python environment with requirements.txt installed. The app only needs the archive at runtime. No credentials or live Gmail data go into the explorer. A keyword lookup returns case evidence. The copy button hands a draft to a human for optional ChatGPT review. Existing live approval logic stays separate.

```powershell
New-Item -ItemType Directory -Force outputs/phase11 | Out-Null
$env:DATABASE_PATH="outputs/phase11/smoke.sqlite"
python -m uvicorn backend.app.main:app --port 8794
# Second terminal
python tests/check_release.py
python -m unittest discover -s tests -p test_intelligence.py
npm install --prefix outputs/phase11/browser playwright-core --no-save --ignore-scripts
$env:NODE_PATH="$PWD/outputs/phase11/browser/node_modules"
node --test tests/test_risk_browser.cjs tests/test_evaluation_ui.cjs
```

Open http://127.0.0.1:8794/intelligence. The local synthetic incident SYNTHETIC-PERSIST-11 retained the same report digest across a server restart. All 149 Python tests passed across two environments. API checks include 100 concurrent requests with eight workers, unsupported questions, invalid IDs, revision boundaries and write rejection. Browser coverage includes mobile width, navigation, contract lookup and simulated PO search. These checks do not establish production throughput or real-world accuracy.

## Deployment checks

For a deployment with persistent SQLite, mount the volume at /data, check the /health endpoint for railway_volume storage and verify the same synthetic incident digest before and after restarting. Keep a volume backup before updating. The public repository excludes local databases and model artifacts.

## Notice replay and cost checks

Under New disruption, expand Replay a synthetic supplier email. Paste the exact synthetic body including the simulation label. The browser sends the single synthetic PO ID, compares whitespace-normalized text locally and opens the latest archived revision only for a match. Changed messages require separate assessment. No email is stored or sent. Cost lookup displays proposed spend and modeled cost separately. Exposure lookup displays the gross amount. The five explorer API tests and both Node tests passed after this change, including edited-message rejection in Edge. The local incident digest remained unchanged after restart.

## Fresh local calculations

In New disruption expand Analyze a synthetic supplier email. Load example fills the generated HIST-058219 message. Recalculate impact extracts the order and revised arrival after checking the rest of the message against the initial synthetic body. Only the order ID and date are transmitted. Replay original still opens the latest matching archive revision.

POST /api/intelligence/{po}/screen?arrival=YYYY-MM-DD uses the original assessment date, order quantity, production jobs, known inbound supply and opening inventory. Planner.inventory calculates the additional gap and customer impact using temporary tables on a read-only connection. The revised arrival must be no earlier than intake or the original due date and before 2027-06-30. The projection assumes release on the next calendar day. The supplier charge is a separate full-tranche estimate before relief and annual cap reconciliation. A partial result can omit unpaid or unallocated impacts. Every result requires review. This screen does not execute purchases, send drafts, refresh ML predictions or carry later quotes into intake.

The API requires the expanded local Phase 2–5 snapshots and the decision archive. Test with tests/test_intelligence.py and tests/test_risk_browser.cjs. For HIST-058219, arrivals of 2026-12-29, 2027-01-01 and 2027-01-04 produced gross amounts of INR 0, 42,000 and 45,000. Quantity and material edits were rejected by the browser.

## Follow-up quote assessment

The New disruption panel requests compare_quotes=true. The follow-up date is the latest saved decision date for this order. Intake costs use the original intake date. The comparison recalculates quantities against existing dated quotations, with no new supplier commitments. The Phase 6 solver maximizes attainable coverage at each deadline then minimizes purchase and freight. Its spend excludes residual risk and carrying costs. An uncovered quantity remains visible. No offer or missing data must never be interpreted as zero cost.

Use an app environment with SciPy and NumPy for the solver. After generating the datasets, run the app in that environment from the repository root.

```powershell
python -m uvicorn backend.app.main:app --port 8794
```

For HIST-058219 the 2026-12-22 comparison evaluated six quotes and selected SUP-0344 for 210 kg, INR 16,930.01 landed. The 2026-12-29 arrival variant produced no purchase. Seven API tests and two Node tests passed with the local solver.

## Save a local assessment for review

After recalculation select Save for review. POST /api/intelligence/{po}/review rebuilds the synthetic calculation and compares its SHA-256 digest with the preview. Changed results require another calculation. Identical submissions reuse one report in the existing incident database. The report records gross exposure before mitigation and separate sourcing spend. It never authorizes execution. The existing approval endpoint requires APPROVAL_API_KEY. Incomplete financial evidence blocks approval. Approval of a complete report acknowledges the simulation only.

Use Incidents → Track an existing incident with the full UUID in a different browser. The test_risk_browser.cjs integration check saves a synthetic report on the local smoke server. test_intelligence.py uses a temporary database for the authenticated approval lifecycle. No external mail or supplier orders are involved.

## Approved synthetic reports

Open Incidents → Details or use /?incident= followed by a tracked UUID. Approval saves final_mitigation alongside the unchanged intake assessment. The deterministic reply requests a delivery confirmation and never discloses alternative supplier prices. Copy draft copies only the message body. There is no send action or mail queue entry. Modeled cost and savings require a matching dated allocation and reconciled cost components. The existing local HIST-058219 approval received its draft separately without repeating approval.
