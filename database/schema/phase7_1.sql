CREATE TABLE policy(label,currency,cutoff,holding_bp,finance_bp,inspection_per_unit,rework_per_unit,restart_paise,threshold);
INSERT INTO policy VALUES('SYNTHETIC OFFLINE','INR','2027-06-30',800,1200,500,2500,100000,85000000);
CREATE TABLE centers AS SELECT plant,plant||'-'||type center,type FROM p3.plants CROSS JOIN (SELECT 'PROCUREMENT' type UNION ALL SELECT 'PRODUCTION' UNION ALL SELECT 'QUALITY' UNION ALL SELECT 'LOGISTICS');
CREATE TABLE materials AS SELECT p.po,p.sid,p.mat,p.plant,p.ordered,p.qty,m.paise standard,p.paise price,p.qty*p.paise purchase,
 lag(p.paise) OVER(PARTITION BY p.plant,p.mat ORDER BY ordered,po) previous_price, nullif(b.avg_paise,0) weighted_cost,m.life_days
 FROM p5.purchase_orders p JOIN p3.materials m USING(mat) LEFT JOIN p3.balances b ON b.plant=p.plant AND b.mat=p.mat AND b.day=date(p.ordered,'-1 day');
CREATE UNIQUE INDEX mat_po ON materials(po);
CREATE TABLE lines AS SELECT line,plant,idle_paise_hour rate,idle_paise_hour*4/10 labor,idle_paise_hour*2/10 machine,idle_paise_hour*1/10 energy,idle_paise_hour*3/10 overhead FROM p3.lines;
CREATE TABLE downtime AS SELECT day,line,plant,idle_minutes,modeled_idle_paise allocated,
 idle_minutes*(labor+machine+energy)/60 variable_estimate,idle_minutes*overhead/60 fixed_estimate FROM p3.production_losses JOIN lines USING(line);
CREATE TABLE sales AS SELECT s.so,s.customer,s.placed,s.due,s.sku,s.qty,s.price,p.variable_cost,s.price*s.qty revenue,(s.price-p.variable_cost)*s.qty margin,
 r.completed,r.remaining,r.late,r.assessed FROM p3.sales s JOIN p3.products p USING(sku) JOIN p4.results r ON r.ref=s.so;
CREATE UNIQUE INDEX so_key ON sales(so);
CREATE VIEW customers AS SELECT customer,count(*) orders,sum(revenue) booked,sum(margin) contribution,sum(remaining*price) open_value FROM sales GROUP BY customer;
CREATE TABLE impacts AS SELECT c.incident,c.job,c.so,c.line,c.units,c.units*s.price revenue_exposed,c.margin_at_risk,c.idle_minutes,
 c.idle_paise,c.penalty,c.need_date,c.forecast_completion FROM src.customer_impact c JOIN sales s USING(so);
CREATE TABLE cases AS SELECT r.*,a.idle_cost,a.customer_liability,a.margin_at_risk,a.supplier_potential,a.relief,i.confidence,v.released,v.hold,v.backlog,v.safety,
 m.weighted_cost,m.life_days FROM s6.requirements r JOIN src.assessments a USING(incident) JOIN src.incidents i USING(incident) JOIN src.inventory v USING(incident) JOIN materials m ON m.po=r.po;
CREATE UNIQUE INDEX case_id ON cases(incident);
-- VALIDATE
SELECT 1 WHERE (SELECT count(*) FROM materials)!=59915 OR (SELECT count(*) FROM sales)!=17934 OR (SELECT count(*) FROM cases)!=9241 OR (SELECT count(*) FROM impacts)!=280;
SELECT incident FROM cases WHERE idle_cost+customer_liability!=unmitigated OR original_price<=0;
SELECT so FROM sales WHERE margin!=revenue-variable_cost*qty OR remaining<0 OR remaining>qty;
SELECT line FROM lines WHERE labor+machine+energy+overhead!=rate;
SELECT po FROM materials WHERE purchase!=price*qty;
