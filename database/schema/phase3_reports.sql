CREATE INDEX ledger_action ON ledger(kind,ref,mat,day);
CREATE INDEX exceptions_ref ON exceptions(reference,kind);
CREATE INDEX impact_job ON shortages(job);
CREATE VIEW customer_impact AS
 SELECT j.job,j.planned,j.line,s.customer,s.sku,s.due,j.qty ordered,
 sum(o.produced) delivered,sum(CASE WHEN o.day<=s.due THEN o.produced ELSE 0 END) on_time,
 j.qty-sum(o.produced) open_units,(j.qty-sum(o.produced))*s.price AS open_sales_paise,
 (j.qty-sum(o.produced))*(s.price-p.variable_cost) AS unresolved_margin_paise,
 max(o.day) last_attempt,CASE WHEN sum(o.produced)=j.qty THEN 'FULFILLED'
 WHEN max(o.version)>=22 THEN 'REVIEW' ELSE 'BACKLOG' END status
 FROM jobs j JOIN sales s USING(so) JOIN products p ON p.sku=s.sku
 JOIN operations o USING(job) GROUP BY j.job;
CREATE VIEW production_losses AS
 WITH capacity AS (SELECT day,line,max(finish_min) busy,
 sum(CASE WHEN reason='MATERIAL' THEN (planned-produced)*4 ELSE 0 END) blocked
 FROM operations GROUP BY day,line)
 SELECT day,line,busy,blocked,min(blocked,usable_min-busy) idle_minutes,
 min(blocked,usable_min-busy)*idle_paise_hour/60 AS modeled_idle_paise
 FROM capacity JOIN lines USING(line) WHERE blocked>0;
CREATE VIEW option_review AS
 SELECT o.*,h.job,h.mat,h.gap,CASE WHEN o.available>=gap AND status='SIMULATED DISPATCH'
 THEN 'IN TRANSIT OR RECEIVED' ELSE 'REVIEW' END AS decision
 FROM options o JOIN shortages h ON h.id=o.shortage;
CREATE VIEW lot_balance AS SELECT l.lot,p.plant,p.mat,l.qty,l.rejected,l.expiry,
 sum(CASE WHEN t.kind='RELEASE' AND t.source!='TRANSIT' THEN t.qty
 WHEN t.kind IN ('ISSUE','EXPIRE') THEN -t.qty ELSE 0 END) AS usable_remaining
 FROM lots l JOIN purchases p USING(po) JOIN ledger t USING(lot) GROUP BY l.lot;
CREATE VIEW inventory_kpis AS SELECT plant,mat,unit,round(sum(b.released*b.avg_paise)*.2/365) holding_cost_paise,
 max(backlog) max_backlog,sum(used) consumed,sum(required) requested,
 sum(CASE WHEN released>45*planning.mean THEN 1 ELSE 0 END) excess_days,
 sum(CASE WHEN backlog>0 THEN 1 ELSE 0 END) shortage_days
 FROM balances b JOIN materials USING(mat) JOIN planning USING(plant,mat)
 WHERE planning.day=substr(b.day,1,7)||'-01' GROUP BY plant,mat;
CREATE VIEW bom_explosion AS SELECT h.parent AS sku,h.revision,h.component AS intermediate,
 d.component AS mat,h.qty*d.qty AS per_product,d.unit,d.loss_bp,h.valid_from,h.valid_to
 FROM bom h JOIN bom d ON h.component=d.parent AND h.revision=d.revision;
CREATE VIEW storage_load AS SELECT day,plant, sum((released+pallet_qty-1)/pallet_qty) pallets,
 sum(released*grams)/1000.0 kg FROM balances JOIN materials USING(mat) GROUP BY day,plant;
CREATE VIEW safety_backtest AS SELECT plant,mat,count(*) reviews,
 sum(CASE WHEN stockout IS NULL THEN 1 ELSE 0 END) no_projected_shortage,
 sum(CASE WHEN breach IS NOT NULL THEN 1 ELSE 0 END) projected_buffer_breaches
 FROM projections GROUP BY plant,mat;
CREATE VIEW planning_metrics AS
 WITH monthly AS (
 SELECT plant,mat,substr(day,1,7) period,sum(used) actual,sum(required) gross,
 sum(used>0) active_days,max(used) peak,min(used) minimum,
 sum(released*avg_paise)/count(*) average_value_paise
 FROM balances GROUP BY plant,mat,substr(day,1,7))
 SELECT *,actual-gross AS variance,actual-lag(actual) OVER(PARTITION BY plant,mat ORDER BY period) AS change_qty
 FROM monthly;
CREATE VIEW order_risk AS
 WITH h AS (SELECT job,count(DISTINCT mat) materials_at_risk,min(day) first_shortage,max(day) last_shortage
 FROM shortages GROUP BY job)
 SELECT c.*,h.materials_at_risk,h.first_shortage,h.last_shortage,e.margin_at_risk AS initial_margin_at_risk,
 e.review AS initial_review,CASE WHEN c.open_units>0 AND c.unresolved_margin_paise>85000000 THEN 1 ELSE 0 END AS current_review
 FROM customer_impact c LEFT JOIN h USING(job) LEFT JOIN exposure e USING(job);
CREATE VIEW replenishment_performance AS
 WITH receipts AS (SELECT po,sum(qty-rejected) AS accepted,max(release) last_release FROM lots
 WHERE release<='2027-06-30' GROUP BY po)
 SELECT p.*,accepted,last_release,r.position,r.rop,r.freight,cap,p.qty*p.paise+r.freight AS landed_paise
 FROM replenishment r JOIN purchases p USING(po) LEFT JOIN receipts USING(po);
CREATE VIEW supply_chain_impact AS
 SELECT p.po,p.sid,p.site,p.plant,p.mat,t.lot,t.day,t.ref job,t.qty consumed,j.so,s.sku,s.customer
 FROM ledger t JOIN lots l USING(lot) JOIN purchases p USING(po) JOIN jobs j ON j.job=t.ref
 JOIN sales s USING(so) WHERE t.kind='CONSUME';
CREATE VIEW safety_summary AS
 SELECT plant,mat,abc,xyz,method,samples,round(mean,3) demand_day,round(lead_mean,2) lead_days,planning.safety,rop,eoq,
 released,backlog,open_supply,released+open_supply-backlog position,unit
 FROM planning JOIN balances USING(plant,mat) JOIN materials USING(mat)
 WHERE planning.day='2027-06-01' AND balances.day='2027-06-30';
CREATE VIEW daily_exposure AS
 WITH loss AS (SELECT day,substr(line,1,8) plant,sum(modeled_idle_paise) idle_paise FROM production_losses GROUP BY day,2),
 costs AS (SELECT dispatch day,dest plant,sum(cost) transfer_paise FROM transfers GROUP BY dispatch,dest),
 premiums AS (SELECT decision day,plant,sum(max(0,p.paise-m.paise)*qty+r.freight) premium_paise
 FROM replenishment r JOIN purchases p USING(po) JOIN materials m USING(mat) GROUP BY decision,plant),
 combined AS (SELECT day,plant FROM loss UNION SELECT day,plant FROM costs UNION SELECT day,plant FROM premiums)
 SELECT combined.day,combined.plant,coalesce(idle_paise,0) idle,coalesce(transfer_paise,0) transfer,
 coalesce(premium_paise,0) premium,coalesce(idle_paise,0)+coalesce(transfer_paise,0)+coalesce(premium_paise,0) modeled_cost_paise
 FROM combined LEFT JOIN loss USING(day,plant) LEFT JOIN costs USING(day,plant) LEFT JOIN premiums USING(day,plant);
CREATE TABLE benchmark_stress(
 po TEXT PRIMARY KEY,supplier TEXT,plant TEXT,mat TEXT,unit TEXT,decision TEXT,deadline TEXT,
 revised_arrival TEXT,remaining INTEGER,opening INTEGER,safety INTEGER,
 baseline_gap INTEGER,delayed_gap INTEGER,incremental_gap INTEGER,
 first_shortage TEXT,buffer_breach TEXT,basis TEXT,FOREIGN KEY(plant,mat) REFERENCES policies);
CREATE VIEW shortage_episodes AS
 WITH days AS (SELECT plant,mat,day,backlog,released,backlog-released AS deficit,
 julianday(day)-row_number() over(partition by plant,mat order by day) AS grp FROM balances
 WHERE backlog>released)
 SELECT plant,mat,min(day) started,max(day) last_short_day,count(*) duration_days,
 max(deficit) peak_deficit FROM days GROUP BY plant,mat,grp;
CREATE VIEW service_by_period AS SELECT substr(planned,1,4) AS year,substr(line,1,8) AS plant,
 count(*) jobs,sum(ordered) ordered,sum(delivered) shipped,sum(open_units) outstanding,
 round(100.0*sum(on_time)/sum(ordered),2) fill_pct,
 round(100.0*avg(on_time=ordered),2) otif_pct,sum(unresolved_margin_paise) unresolved_margin_paise
 FROM customer_impact WHERE due<='2027-06-30' GROUP BY 1,2;
