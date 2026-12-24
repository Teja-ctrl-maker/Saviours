# Phase 4 | Synthetic contracts and obligations

This offline dataset links the Phase 2 supplier history and Phase 3 production simulation to synthetic contract terms. It contains no real commitments, notices, legal findings or payments. It never calls Gmail or changes Railway, the live approval workflow or either source database. The simulation closes on 30 June 2027. Dates are calendar days in India. Money is integer INR paise. Divide by 100 for rupees. A basis point is 0.01%.

## Reproduce and verify

Run from Saviours with the two validated source databases in outputs/phase2 and outputs/phase3. Use Python 3.11+ with ReportLab and PyMuPDF. The existing laptop installation has PyMuPDF and a project-local ReportLab under outputs/phase4/vendor. In a new isolated environment install both packages with pip first. No PDF library is needed for the rule-only tests.

```powershell
$env:PYTHONPATH="outputs/phase4/vendor;outputs/geography/vendor"
python backend/sourcing_demo/scripts/phase4.py
python backend/sourcing_demo/scripts/phase4.py --verify
python -m unittest discover -s tests -p test_phase4.py -v
```

The first command after configuration rebuilds the snapshot in an isolated temporary directory, validates it and publishes the files. Close open CSV and SQLite viewers before rebuilding. The verification command opens the published files read-only, rechecks evidence, calculations, PDF texts and all saved hashes. The initial run used Python 3.14, ReportLab 5.2.0 and PyMuPDF 2.1. Different library versions may change PDF bytes. The test suite skips snapshot-specific tests if the database does not exist.

## Data flow and ownership

```text
Phase 2 commercial terms, capabilities, orders, messages, outages, invoices
          + Phase 3 purchases, lots, jobs, sales, dispatches, planning costs
          -> counterparty, effective version, schedule and order scope
          -> approved changes and event evidence -> obligation tests
          -> delay assessment and monthly service levels -> claim events
          -> exposure ledger, citations, CSVs and validation manifest

Existing demo register + independent benchmark scenarios -> benchmark only
```

| Area | Implementation and interpretation |
|---|---|
| 4A–C | 500 direct suppliers and 120 customers have one agreement each. The 200 upstream candidates have no direct agreements. No parent guarantee is inferred. Procurement and price schedules use Phase 2 capabilities, sites, tiers, certificates and commercial terms. Sales scope retains product, plant and job BOM revision. The trace table links consumed lots to jobs. Consumption alone cannot establish fault. |
| 4D–E | Each agreement has a first revision effective from 2023 or supplier onboarding if later, and a renewal from 2026. Orders retain the version known at placement. Signed amendments change only the named order and clause. An ETA never overrides the original date. A waiver cancels delay damages without erasing lateness. |
| 4F | Each version has one PDF with seven core clauses and order-specific annex entries. The clauses table records the section hierarchy, page, cross-reference, exact text and visibility date. Clauses are short enough to use whole. The citations view filters annexes by order. Use order_terms for historical visibility. Raw PDFs include subsequent changes and must not be used as historical prompts. No embeddings or vector service are needed at this stage. |
| 4G | Obligations cover delivery, confirmation, partial supply, payment, notice, replacement, qualification and continuity. Missing evidence gives REVIEW. Customer invoices are unavailable, so their payment deadlines remain unknown. Supplier delivery uses gross arrival, with rejects assessed separately. Customer performance uses dispatch. Both are distinct from inventory release. |
| 4H | Six delay methods cover fixed daily, daily percentage, commenced week, marginal tiers, per-unit and one-time amounts. Decimal arithmetic rounds half up once after the line cap. The shared annual delay ceiling is consumed in assessment date and order ID order. Variable amounts use delayed tranches when permitted. Quality awards use rejected units. Monthly credits require five eligible orders, no overlapping awards and a missed target. Procurement, freight, warranty and minimum-volume formulas are tested but awards remain unknown without signed schedules or attributable expense evidence. |
| 4I–J | Simulated grid relief requires a connected facility, overlapping production days, utility evidence, timely notice and mitigation. Supply input events are excluded. Claims keep an append-only sequence of calculated, filed, disputed, accepted, settled, credit, payment and recovery events as applicable. Late filings expire. |
| 4K–L | The permissions matrix covers seven actions. All 164 Phase 3 options retain their original operational status plus a contract review requirement. No action is authorized automatically. Gross exposure sums modeled idle, premium and transfer costs plus assessed customer liabilities. Net subtracts only realized simulated supplier receipts. Customer assessments remain gross even if subsequently disputed. This is a conservative planning measure, not cash accounting. Unallocated service credits use PORTFOLIO. Job margin at risk stays separate. The daily gross review flag uses INR 850,000. Confidence and live approval routing remain outside this layer. |
| 4M–N | The 1,500 scenarios stay separate from historical balances. Existing MSA formulas use forecast completion with no relief assumed. Only documented original line values support percentage calculations. Source hashes, joins, quantity balances, temporal rules, award caps, ledger totals and cited pages are checked before publication. |

## Inspect an order

Use the project root with Python. The contract lookup returns only information available on the selected date. Results, SLA and claim exports describe the final snapshot and can contain later evidence.

```python
from contextlib import closing
from backend.sourcing_demo.scripts import phase4 as p
from backend.sourcing_demo.scripts.contract_rules import order_terms

with closing(p.connect(p.OUT, readonly=True)) as db:
    ref = "SO-FG-1-012024-10-14"
    terms = order_terms(db, ref, "2024-10-17")
    print(terms["doc"], terms["deadline"])
    print(dict(db.execute("SELECT * FROM results WHERE ref=?", (ref,)).fetchone()))
```

For this sales order, 47 of 51 units were dispatched on October 14 and the remaining four on October 27. The deadline was October 17. Clause 2.2 of SG-C-100-R1 charges a one-time 600,000 paise, or INR 6,000, for late completion. The 10-day delay does not multiply this flat amount.

## Validation checkpoint and limitations

The local snapshot covers 59,915 purchases and 17,934 sales. A second build matched the database, PDF hashes and all eight CSVs. Of 77,849 orders, 74,453 were closed, 158 waived, 3,030 incomplete and 208 awaiting relief evidence. Four further missing-evidence relief cases have approved waivers. The benchmark has 515 price gaps. No missing amounts are filled with invented prices.

All 120 source customers permit split delivery. The prohibited case is covered by a unit test. The two supplier/customer profiles use priority or reserved capacity. Stable ID-based draws choose rate families, change requests, notice evidence and claim outcomes. These are design assumptions, not fitted estimates. Treat the modeled frequency and monetary totals as test data. Quality is measured using summed units per agreement month, so mixed material units can distort that metric. Separate unit-specific service measures would be useful before operational use. A failed check stops publication. Rebuild against the matching validated sources and rerun verification before reusing the output.
