-- Phase 2B site functions and evidence. All premises and operating assumptions are synthetic.
CREATE TABLE facility_functions(
 site TEXT REFERENCES facilities, activity TEXT, PRIMARY KEY(site,activity));
INSERT INTO facility_functions SELECT site,function FROM facilities;
INSERT OR IGNORE INTO facility_functions SELECT site,'warehouse' FROM warehouses;
INSERT INTO facility_functions SELECT site,'quality inspection' FROM facilities WHERE function='plant';

CREATE TABLE workforce(
 site TEXT PRIMARY KEY REFERENCES facilities, permanent INTEGER, temporary INTEGER,
 external_contractors INTEGER, maintenance INTEGER, quality INTEGER, operations INTEGER,
 admin INTEGER, cross_trained INTEGER, absence_pct INTEGER,
 CHECK(permanent+temporary=maintenance+quality+operations+admin));
INSERT INTO workforce
 SELECT site,employees-employees/10,employees/10,employees/15,
 CASE WHEN function='plant' THEN employees/10 ELSE 0 END,
 CASE WHEN function='plant' THEN employees/12 ELSE 0 END,
 employees-employees/8-CASE WHEN function='plant' THEN employees/10+employees/12 ELSE 0 END,
 employees/8,employees/5,2+employees%5 FROM facilities;

CREATE VIEW facility_resilience AS
 SELECT site,supplier_id,zone_id,city,region,peak_kw,critical_kw,backup_kw,
 CASE WHEN consumption_lph>0 THEN round(1.0*fuel_l/consumption_lph,1) ELSE 0 END AS generator_hours,
 round(100.0*backup_kw/peak_kw,2) AS backup_pct,backup_kw>=critical_kw AS covers_critical_load,
 round(1.0*water_reserve_l/water_l_day,2) AS water_days,plan,target_hours,modeled_recovery_hours,
 modeled_recovery_hours-target_hours AS recovery_gap_hours,
 shifts*(shift_minutes-break_minutes)*days_per_week-maintenance_min_week AS weekly_minutes
 FROM facilities JOIN utilities USING(site) JOIN continuity USING(site) JOIN schedules USING(site)
 JOIN industrial_zones USING(zone_id) JOIN cities USING(city_id) JOIN regions USING(region_id);

CREATE TABLE warehouse_links(
 origin TEXT REFERENCES facilities,storage_site TEXT REFERENCES warehouses,
 arrangement TEXT, PRIMARY KEY(origin,storage_site));
INSERT INTO warehouse_links
 SELECT a.site,b.site,CASE WHEN a.site=b.site THEN 'ON SITE' ELSE 'INTERNAL TRANSFER' END
 FROM facilities a JOIN facilities b USING(supplier_id) JOIN warehouses w ON w.site=b.site
 WHERE a.function='plant';

CREATE VIEW transport_nodes AS SELECT node,zone_id,city_id,city,timezone,'SIMULATED FREIGHT HUB' AS kind
 FROM networks JOIN industrial_zones USING(zone_id) JOIN cities USING(city_id) WHERE kind='freight';
CREATE VIEW facility_plant_routes AS
 SELECT r.*,node AS freight_hub,c.city AS destination_city,
 round(estimated_km/45.0,1) AS estimated_driving_hours
 FROM routes r JOIN connections USING(site) JOIN transport_nodes USING(node)
 JOIN buyer_plants b USING(plant_id) JOIN cities c ON c.city_id=b.city_id
 WHERE r.mode='road estimate';

CREATE VIEW facility_exposure AS SELECT site,supplier_id,zone_id,city,region,hazard,simulated_level,
 protected,modeled_loss_pct,modeled_recovery_hours,'SYNTHETIC SCENARIO' AS source
 FROM facilities JOIN exposure USING(site) JOIN hazard_profiles USING(zone_id,hazard)
 JOIN continuity USING(site) JOIN industrial_zones USING(zone_id) JOIN cities USING(city_id)
 JOIN regions USING(region_id);
CREATE VIEW capacity_by_month AS SELECT resource,site,supplier_id,kind,month,machines,
 CASE WHEN kind='production' THEN round(availability_pct*performance_pct*yield_pct/10000.0,2) END AS oee_pct,
 normal_min,outage_min,maintenance_min,other_commitments_min,reserve_min,used_min,
 free_min-used_min AS remaining_min,event_id FROM resource_month JOIN resources USING(resource)
 JOIN facilities USING(site);
CREATE TABLE transfer_qualifications(
 capability INTEGER REFERENCES capabilities,destination TEXT REFERENCES facilities,
 compatible INTEGER,tooling_hours INTEGER,approval_date TEXT,expires TEXT,
 cost_paise INTEGER,PRIMARY KEY(capability,destination),
 CHECK(approval_date IS NULL OR compatible=1));
CREATE VIEW transfer_review AS
 WITH assessment AS (
 SELECT origin,destination,e.material_id,e.plant_id,e.capability,setup_hours,tooling_hours,
 cost_paise,approval_date,expires,e.certificate AS origin_certificate,
 c.certificate AS target_certificate,capacity.remaining_min,
 CASE WHEN compatible=0 THEN 'INCOMPATIBLE PROCESS'
 WHEN approval_date IS NULL THEN 'PENDING QUALIFICATION'
 WHEN approval_date>'2026-12-31' OR expires<'2026-12-31' THEN 'OUTSIDE APPROVAL'
 WHEN c.certificate IS NULL THEN 'MISSING CERTIFICATE'
 WHEN c.status!='ISSUED' OR '2026-12-31' NOT BETWEEN c.valid_from AND c.valid_to THEN 'INVALID CERTIFICATE'
 WHEN capacity.remaining_min IS NULL OR capacity.remaining_min<=(setup_hours+tooling_hours)*60
 THEN 'INSUFFICIENT CAPACITY' ELSE 'QUALIFIED / CHECK ORDER QUANTITY AND TIMING' END AS status
 FROM transfer_options JOIN eligibility e ON e.site=origin
 JOIN transfer_qualifications q USING(capability,destination)
 LEFT JOIN certificates c ON c.site=destination AND c.scope='QMS'
 LEFT JOIN capacity_by_month capacity ON capacity.site=destination AND capacity.month='2026-12')
 SELECT * FROM assessment;
CREATE VIEW upstream_exposure AS
 SELECT direct_id,upstream_id,input_category,share_pct,buffer_days,switching_days,
 max(0,switching_days-buffer_days) AS uncovered_days,switch_cost_paise,
 coalesce(d.parent_company_id=u.parent_company_id,0) AS common_owner
 FROM dependencies JOIN suppliers d ON d.supplier_id=direct_id JOIN suppliers u ON u.supplier_id=upstream_id;
CREATE VIEW quality_history AS
 SELECT order_id,batch,supplier_id,material_id,site,arrival,shipments.qty AS inspected,rejected,
 shipments.qty-rejected AS accepted,defect,corrective_action,round(rejected*1000000.0/shipments.qty,1) AS ppm
 FROM shipments JOIN orders USING(order_id) JOIN eligibility USING(capability);
CREATE VIEW relationship_events AS
 SELECT order_id,supplier_id,thread_id,sent,direction,messages.kind,body,source
 FROM messages JOIN orders USING(order_id) JOIN eligibility USING(capability);
CREATE VIEW order_impact AS
 SELECT o.order_id,e.supplier_id,e.site,e.plant_id,e.material_id,o.cause,
 o.event_id,d.source_id,d.started,d.duration_days,o.due,r.complete,r.otif
 FROM orders o JOIN eligibility e USING(capability) JOIN order_results r USING(order_id)
 LEFT JOIN disruptions d ON d.event_id=o.event_id;

CREATE VIEW available_financials AS SELECT * FROM financial_indicators
 WHERE available_on<='2026-12-31';
CREATE VIEW supplier_history_as_of_po AS
 WITH eligible_orders AS (
 SELECT b.po_id,b.order_date,o.order_id,o.qty,o.due,
  sum(CASE WHEN s.arrival<=o.due THEN s.qty ELSE 0 END) AS timely,
  sum(s.qty) AS inspected,sum(s.rejected) AS rejected
 FROM benchmark_links b JOIN orders o ON o.capability=b.capability
  AND o.due BETWEEN date(b.order_date,'-365 days') AND date(b.order_date,'-1 day')
 LEFT JOIN shipments s ON s.order_id=o.order_id AND s.arrival<b.order_date
 GROUP BY b.po_id,o.order_id)
 SELECT po_id,order_date,material_id,unit,count(order_id) AS due_lines,
 round(avg(100.0*(timely>=qty)),2) AS otif_pct,sum(inspected) AS inspected,
 round(100.0*sum(rejected)/sum(inspected),3) AS reject_pct
 FROM benchmark_links JOIN capabilities USING(capability) JOIN materials USING(material_id)
 LEFT JOIN eligible_orders USING(po_id,order_date) GROUP BY po_id;
