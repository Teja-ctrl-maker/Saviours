# SupplyGuard Phase 2 data guide

**All companies, facilities, assignments, finances, disruptions and correspondence are synthetic.** The geographic references describe real cities. The snapshot is dated 31 December 2026. No inbox, real supplier directory or production incident database is required.

## Build and verify

Run in PowerShell from the Saviours root using Python 3.10 or newer and an environment with the application requirements for the full test suite. PyShp reads polygons. tzdata provides time zone definitions on Windows. Both are confined to the offline tools in these commands.

```powershell
python -m pip install --target outputs/geography/vendor pyshp==2.3.1 tzdata==2026.2
$env:PYTHONPATH = "outputs/geography/vendor"
python backend/sourcing_demo/scripts/supplier_master.py
python backend/sourcing_demo/scripts/phase2.py
python -m unittest discover -s tests -p test_phase2.py -v
python -m unittest discover -s tests
```

The initial geographic build downloads four public files into outputs/geography/sources. Rebuilds reuse the cache. Keep these source files with the validation report to reproduce a particular release. Upstream downloads can change. Close database viewers before rebuilding on Windows. Each run regenerates the dedicated exports. A failed check raises an error. Check the final PASS and hashes before using a release.

The input master is read via a read-only SQLite connection. The Phase 1 history is a separate experiment. Phase 2 reads the scenario and offer files and generates its own three-year ledger. Do not concatenate the two histories. The benchmark answer keys are never read.

## Geographic references

City names, coordinates, time zones and administrative identifiers come from [GeoNames](https://www.geonames.org/) under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). The builder selects 37 city records from [the GeoNames export](https://download.geonames.org/export/dump/), uses ASCII city labels and normalizes Baden-Württemberg. The source date is the record modification date. The [Natural Earth Admin 1 polygons](https://www.naturalearthdata.com/downloads/10m-cultural-vectors/10m-admin-1-states-provinces/) are public domain. The builder matches regional codes, tests point containment including holes and multiple polygons, checks country codes, verifies expected time zones, and reconciles city, region and country for every headquarters. The checksums and source URLs are in outputs/geography/validation.json.

The original buyer plants had identifiers only. Their assumed city assignments are Chakan (01), Sriperumbudur (02), Sanand (03), Manesar (04) and Pithampur (05). Use the city_id field for joins. Industrial zones, power networks, water providers and freight hubs are fictional groupings. Site coordinates refer to the city reference point. Parcel suitability, water clearance, precise factory positions, measured hazard rates and actual road routes cannot be inferred. The route estimates use a great-circle baseline plus an assumed detour and local access distance. They are unsuitable for navigation.

## Data model and interpretation

Open outputs/phase2/synthetic_phase2.sqlite in a SQLite client. The CSVs contain selected views. Site identifiers link premises to suppliers. A capability links a resource at one site to a material and a buyer plant. For procurement questions join on capability rather than supplier alone.

| Stage | Evidence and use |
|---|---|
| 2A | suppliers, corporate_groups and common_ownership preserve legacy aliases, corporate links and the distinction between 500 direct and 200 possible upstream companies. |
| 2B | site_directory, facility_functions, workforce, schedules, warehouses, warehouse_links, networks, connections, routes, facility_exposure and facility_resilience describe shared risks. Employees reconcile to the master. External contractors are separate. Generator hours assume constant load. Facility recovery targets are distinct from simulated recovery estimates. |
| 2C | financials has 12 quarters per company in local currency minor units. available_financials excludes unpublished quarters. financial_indicators also contains future releases for audit. Cash flow is a simplified proxy. Profit, equity, working capital, leverage and credit utilization reconcile to the modeled components. These are management simulation records. |
| 2D | resources represents a pooled production line, dispatch team or broker at a site. capacity_by_month uses staffed shifts, maintenance, equipment availability, performance and yield. Other demand, disruption downtime and reserves consume minutes before buyer orders. The simulation limits monthly usage. It does not provide exact machine sequencing or daily dispatch guarantees. |
| 2E | capabilities contains pack sizes, minimum lots, changeover time and unit processing time. Benchmark quantities constrain packs. transfer_review evaluates alternate factories using separate process, tooling, capacity and certification records. A qualified option still requires an order-specific schedule. |
| 2F | commercial_terms, buyer_relationships, payment_history and sourcing_concentration show negotiated terms, order volumes, spend, late payments and buyer dependency. The spend-to-sales ratio is retrospective using all 12 accounting quarters. Compare currencies only after conversion. |
| 2G | price_tiers, negotiations and quotes store the lot-based concession, requested and accepted extra discounts, negotiated unit price and freight. Buyer amounts use integer INR paise. A percentage point is 100 basis points. Benchmark median offer prices set synthetic material scales, so this history is unsuitable as an independent benchmark price forecast. |
| 2H | shipments, quality_history and order_results track partial batches. On-time in-full (OTIF) requires all ordered units by the deadline. The material_quality view separates supplier, site, material, plant and unit before calculating rejection rates. Never add pieces, kilograms and metres. Invoices charge accepted units plus fixed freight after complete physical receipt. Null payment dates mean unpaid at cutoff. |
| 2I | certificates are fictional quality and trading records. eligibility distinguishes missing, expired and unknown evidence at snapshot time. Incumbent qualification is assumed to align with existing orders. Benchmark service status alone does not prove qualification. |
| 2J | dependencies and common_inputs connect direct companies to upstream companies by input family. Modeled shares sum to 100% per direct company. upstream_exposure measures the gap between switching time and inventory buffer. This is one upstream tier with one representative input family per supplier. |
| 2K | messages, commitments, relationship_events and communication_metrics use synthetic templates. Each thread references its own HIST order. Revisions, response times, escalations and quality requests are derived from dated events. No messages are sent. |
| 2L | 36 monthly simulation steps include shared outages, buffered upstream shortages and financial pressure using the latest published quarter. Each resource uses the largest modeled disruption for that month. The cause is a monthly simulation indicator. validation.json lists the checks, counts, exclusions and output hashes. |

## Example questions

### Which supplier and site are assigned to PO-000017, and what was known before the order?

```sql
SELECT b.po_id, b.supplier_id, b.material_id, b.site, b.city, b.plant_id,
       h.order_date, h.due_lines, h.otif_pct, h.inspected, h.reject_pct
FROM benchmark_context b JOIN supplier_history_as_of_po h USING(po_id)
WHERE b.po_id='PO-000017';
```

This view counts only matching lines due in the prior 365 days, with receipts strictly before the order date. The benchmark scenario and HIST records remain independent. Zero due lines means no performance estimate. Contract IDs refer to the existing scenario agreements. The output does not calculate new contractual penalties.

### Which suppliers depend on a shared utility and have insufficient generator capacity?

```sql
SELECT c.node, r.site, r.supplier_id, r.critical_kw, r.backup_kw, r.generator_hours
FROM connections c JOIN shared_infrastructure n USING(node)
JOIN facility_resilience r USING(site)
WHERE n.kind='grid' AND r.covers_critical_load=0
ORDER BY c.node, r.site;
```

### Which orders were affected by the same upstream disruption?

```sql
SELECT event_id,source_id,count(DISTINCT supplier_id) AS suppliers,count(*) AS orders
FROM order_impact WHERE cause='INPUT_SHORTAGE'
GROUP BY event_id,source_id HAVING count(DISTINCT supplier_id)>1
ORDER BY orders DESC;
```

### Which financial statement was available on a particular date?

```sql
SELECT * FROM financial_indicators
WHERE supplier_id='SUP-0001' AND available_on<='2026-09-18'
ORDER BY available_on DESC LIMIT 1;
```

## Validation boundary

The checks establish internal consistency, source matching and repeatability with the same seed and reference files. Company behavior, production rates, credit conditions, quality and hazard distributions have not been calibrated against actual ERP data. The benchmark includes independent quotations with repeated IDs across scenarios. Use the composite scenario and quote ID. Never sum their availability across scenarios. The offline data is separate from the dashboard and is not evidence of real commitments.

## Verified local checkpoint

The Phase 2A–2L build produced 700 supplier profiles, 2,026 modeled sites, 5,465 capability records, 8,400 quarterly statements, 960 upstream links and 59,074 simulated orders. The ledger contains 68,374 shipment batches and 256,245 synthetic messages. All 1,500 benchmark orders and 18,989 quote rows retained their original supplier identities. The final two runs reproduced identical SQLite and 13 CSV checksums using the cached source files. The 28 named ledger queries and the full 48-test Python suite passed.

An earlier build assigned incompatible pack sizes to 851 benchmark lines and let 103 confirmations follow dispatch. The generator now restricts packs to divisors compatible with existing quantities and leaves sufficient time for confirmation before the earliest split shipment. Both violation counts are zero. Material-level quality calculations separate pieces, metres and kilograms. Three direct suppliers have no qualifying order history and 73 benchmark orders lack prior matching due lines. Their missing performance metrics stay blank.

For PO-000017 the first example query returns ten prior due lines, 100% OTIF and 1.647% rejection across 850 inspected pieces. This is a simulated historical result and cannot establish future performance. Dashboard integration and live deployment remain outside Phase 2.
