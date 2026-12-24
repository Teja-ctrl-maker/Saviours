CREATE TABLE metadata(label,hashes,seed);
CREATE TEMP TABLE past AS SELECT po,sid,completed,due,ordered,qty FROM p5.purchase_orders;
CREATE INDEX past_key ON past(sid,completed);
CREATE TEMP TABLE ratios AS SELECT * FROM fin.ratios;
CREATE INDEX ratio_key ON ratios(sid,available_on);
CREATE TABLE orders AS
WITH history AS (SELECT p.po,count(b.po) samples,max(b.completed) history_through,
 avg(b.completed>b.due) late90,avg(max(0,julianday(b.completed)-julianday(b.due))) delay90,
 avg(CASE WHEN b.completed>=date(p.ordered,'-30 days') THEN b.completed>b.due END) late30,
 avg(julianday(b.completed)-julianday(b.ordered)) lead90,avg(b.qty) volume90
 FROM p5.purchase_orders p LEFT JOIN past b ON b.sid=p.sid AND b.completed BETWEEN date(p.ordered,'-90 days') AND date(p.ordered,'-1 day') GROUP BY p.po)
SELECT p.po id,p.sid,p.site,p.plant,p.mat,p.ordered day,p.due,p.completed,p.contract_due,p.qty,p.paise,
 p.qty*p.paise amount,julianday(p.due)-julianday(p.ordered) lead,cast(substr(p.ordered,6,2) AS int) month,
 r.estimated_km km,r.transit_days transit,c.minimum_qty moq,c.pack,c.seconds_per_unit seconds,
 h.samples,h.history_through,h.late90,h.delay90,h.late30,h.lead90,p.qty/nullif(h.volume90,0) size_ratio,
 f.available_on financial_date,f.liquidity,f.leverage,f.profit_margin,f.cash_ratio,
 v.grace,v.rate,v.cap_bp,v.method,v.doc,
 CASE WHEN p.due<'2027-06-30' THEN (p.completed IS NULL OR p.completed>p.due) END late,
 CASE WHEN p.completed IS NOT NULL THEN max(0,julianday(p.completed)-julianday(p.due)) END duration,
 CASE WHEN p.contract_due<'2027-06-30' THEN (p.completed IS NULL OR p.completed>p.contract_due) END contractual,
 z.zone_id,s.parent_company_id parent
 FROM p5.purchase_orders p JOIN history h ON h.po=p.po JOIN p2.facilities z ON z.site=p.site AND z.supplier_id=p.sid
 JOIN p2.suppliers s ON s.supplier_id=p.sid JOIN p2.routes r ON r.site=p.site AND r.plant_id=p.plant
 JOIN p2.capabilities c ON c.capability=p.cap JOIN p4.versions v ON v.doc=p.doc AND v.known<=p.ordered
 LEFT JOIN ratios f ON f.sid=p.sid AND f.available_on=(SELECT max(available_on) FROM ratios x WHERE x.sid=p.sid AND x.available_on<p.ordered);
CREATE UNIQUE INDEX order_key ON orders(id);
CREATE INDEX supplier_time ON orders(sid,day);
CREATE TABLE financial AS SELECT supplier_id sid,available_on day,period_end,1.0*profit/nullif(revenue,0) margin,
 1.0*current_assets/nullif(current_liabilities,0) liquidity,1.0*cash/nullif(current_liabilities,0) cash_ratio,
 1.0*debt/nullif(assets,0) leverage,1.0*credit_used/nullif(credit_limit,0) utilization,
 1.0*operating_cash_flow/nullif(revenue,0) cash_flow,operating_cash_flow<0 previous_negative,
 lead(available_on) OVER w maturity,lead(operating_cash_flow<0) OVER w stress
 FROM p2.financials WINDOW w AS (PARTITION BY supplier_id ORDER BY available_on);
CREATE TABLE validation(name TEXT PRIMARY KEY,n);
INSERT INTO validation SELECT 'linked decisions',count(*) FROM ten.reports t JOIN d8.recommendations r USING(version)
 JOIN k.contexts x USING(version) JOIN fin.cases c ON c.incident=r.incident JOIN s6.requirements q ON q.incident=c.incident
 JOIN orders p ON p.id=c.po JOIN p3.materials m ON m.mat=p.mat JOIN src.incidents i ON i.incident=c.incident
 WHERE t.incremental=q.target AND x.target=q.target AND t.gross=c.unmitigated AND r.po=x.po AND p.doc=t.doc AND i.po=r.po;
-- VALIDATE
SELECT 1 WHERE (SELECT count(*) FROM orders)!=59915 OR (SELECT count(*) FROM financial)!=8400 OR (SELECT n FROM validation)!=10081;
SELECT id FROM orders WHERE history_through>=day OR financial_date>=day OR lead<=0 OR (completed IS NULL AND duration IS NOT NULL);
SELECT sid FROM financial WHERE maturity<=day;
SELECT 1 WHERE (SELECT count(*) FROM orders WHERE day<'2027' AND duration>0)!=8812;
