CREATE TABLE claims AS SELECT c.claim,c.ref,c.doc,c.section,c.kind,c.opened,c.amount,v.side,
 max(CASE WHEN e.status='SUBMITTED' THEN e.amount END) submitted,max(CASE WHEN e.status='ACCEPTED' THEN e.amount END) accepted,
 max(CASE WHEN e.status='SETTLED' THEN e.amount END) settled,sum(CASE WHEN e.status='RECOVERED' THEN e.amount ELSE 0 END) recovered,
 sum(CASE WHEN e.status='PAID' THEN e.amount ELSE 0 END) paid,max(e.day) latest FROM p4.claims c JOIN p4.events e USING(claim)
 JOIN p4.versions x USING(doc) JOIN p4.agreements v ON x.id=v.id GROUP BY c.claim;
CREATE UNIQUE INDEX claim_id ON claims(claim);
CREATE TABLE quality AS SELECT b.po,b.batch,b.release,b.qty,b.rejected,
 b.rejected*inspection_per_unit sorting,b.rejected*7/10*rework_per_unit rework,
 (b.rejected-b.rejected*7/10)*m.price scrap_proxy FROM p5.batches b JOIN materials m USING(po) CROSS JOIN policy WHERE b.release<=cutoff;
CREATE TABLE offer_cost AS SELECT p.incident,p.id plan,a.rfq,q.sid,a.qty,a.price,a.freight,a.qty*a.price purchase,
 a.qty*a.price*v.advance/100 advance,v.terms,v.issued,v.arrival,a.usable,c.original_price,
 c.original_qty,c.day,c.mat,c.plant,c.life_days FROM s6.allocations a JOIN s6.plans p ON a.plan=p.id JOIN cases c USING(incident)
 JOIN s6.quotes v ON v.rfq=a.rfq AND v.revision=2 JOIN s6.rfqs f ON f.id=a.rfq JOIN s6.qualifications q ON q.cap=f.cap;
CREATE INDEX offer_id ON offer_cost(plan,rfq);
CREATE TABLE excess AS WITH inventory AS (
 SELECT p.id plan,c.incident,c.day,c.target,c.original_price,c.life_days,coalesce(sum(o.qty),0) supplied,
 (SELECT mean FROM p3.planning s WHERE s.plant=c.plant AND s.mat=c.mat AND s.day<c.day ORDER BY s.day DESC LIMIT 1) consumption
 FROM s6.plans p JOIN cases c USING(incident) LEFT JOIN offer_cost o ON o.plan=p.id GROUP BY p.id)
 SELECT *,supplied*original_price inventory_value,CASE WHEN supplied=0 THEN 0 WHEN consumption>0 THEN min(life_days,cast(ceil(supplied/consumption) as integer)) END storage_days,
 CASE WHEN consumption>0 THEN max(0,supplied-cast(consumption*life_days as integer))*original_price END writeoff
 FROM inventory;
CREATE UNIQUE INDEX excess_plan ON excess(plan);
CREATE TABLE cashflows(id TEXT PRIMARY KEY,scenario,ref,day,kind,signed_paise,basis);
INSERT INTO cashflows SELECT 'INV-'||order_id,'HISTORY',order_id,coalesce(paid,due),'INVOICE',-amount_paise,case when paid is null then 'DUE' else 'PAID' end FROM p2.invoices;
INSERT INTO cashflows SELECT 'CL-'||claim||'-'||seq,'HISTORY',claim,day,status,case when status='PAID' then -amount else amount end,'POSTED' FROM p4.events WHERE status IN ('RECOVERED','PAID');
INSERT INTO cashflows SELECT plan||'-'||rfq||'-A',plan,incident,issued,'ADVANCE',-advance,'PROJECTION' FROM offer_cost UNION ALL
 SELECT plan||'-'||rfq||'-B',plan,incident,date(arrival,'+'||terms||' days'),'BALANCE',advance-purchase,'PROJECTION' FROM offer_cost UNION ALL
 SELECT plan||'-'||rfq||'-F',plan,incident,arrival,'FREIGHT',-freight,'PROJECTION' FROM offer_cost;
CREATE INDEX flow_scenario ON cashflows(scenario);
CREATE VIEW liquidity AS SELECT scenario,day,sum(signed_paise) net,sum(sum(signed_paise)) OVER(PARTITION BY scenario ORDER BY day) cumulative FROM cashflows GROUP BY scenario,day;
-- VALIDATE
SELECT 1 WHERE (SELECT count(*) FROM claims)!=56349 OR (SELECT count(*) FROM excess)!=3360;
SELECT claim FROM claims WHERE recovered+paid>amount OR recovered>coalesce(settled,0) OR (side='SALE' AND recovered>0);
SELECT po FROM quality WHERE rejected>qty OR min(rejected,rework,sorting,scrap_proxy)<0;
SELECT id FROM s6.plans LEFT JOIN (SELECT scenario,sum(signed_paise) n FROM cashflows GROUP BY scenario) ON scenario=id WHERE landed+coalesce(n,0)!=0;
SELECT plan FROM excess WHERE storage_days>life_days OR supplied<0;
