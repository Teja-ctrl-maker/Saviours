CREATE TABLE ratios AS SELECT supplier_id sid,available_on,period_end,
 1.0*current_assets/nullif(current_liabilities,0) liquidity,1.0*(current_assets-inventory)/nullif(current_liabilities,0) quick,
 1.0*debt/nullif(equity,0) leverage,1.0*profit/nullif(revenue,0) profit_margin,
 1.0*operating_cash_flow/nullif(current_liabilities,0) cash_ratio,
 100+400*(current_assets<current_liabilities)+300*(profit<0)+200*(credit_used*10>credit_limit*9) pd_bp FROM p2.financials;
CREATE INDEX ratios_date ON ratios(sid,available_on);
CREATE TABLE risk AS SELECT o.plan,o.rfq,o.sid,o.day,o.advance,r.available_on,r.pd_bp,6000 lgd_bp,
 (o.advance*r.pd_bp*6+50000)/100000 expected_loss FROM offer_cost o LEFT JOIN ratios r ON r.sid=o.sid AND r.available_on=(SELECT max(available_on) FROM ratios x WHERE x.sid=o.sid AND x.available_on<=o.day);
CREATE TABLE ledger(event TEXT PRIMARY KEY,source,ref,day,category,amount,basis);
INSERT INTO ledger SELECT 'P4-'||entry,'p4.ledger',ref,day,category,case when category='RECOVERED' then -amount else amount end,'HISTORY' FROM p4.ledger;
INSERT INTO ledger SELECT 'JOB-'||job,'src.customer_impact',job,min(need_date),'SHARED_JOB',max(idle_paise)+max(penalty),'FORECAST' FROM impacts GROUP BY job;
CREATE TABLE attribution AS WITH shares AS (SELECT l.event,i.incident,l.amount,count(*) over(partition by job) n,row_number() over(partition by job order by incident) seq FROM impacts i JOIN ledger l ON l.event='JOB-'||job)
 SELECT event,incident,amount/n+(seq<=amount%n) allocated FROM shares;
CREATE TABLE scenarios(id TEXT PRIMARY KEY,incident REFERENCES cases(incident),plan,mode,landed,credit,fee,storage,finance,writeoff,residual,mean_loss,var95,cvar95,service_bp,scope,ecl);
CREATE INDEX scenario_incident ON scenarios(incident);
-- VALIDATE
SELECT 1 WHERE (SELECT count(*) FROM scenarios)!=11760 OR (SELECT count(*) FROM risk)!=(SELECT count(*) FROM offer_cost);
SELECT plan FROM risk WHERE available_on>day OR expected_loss>advance;
SELECT event FROM ledger JOIN (SELECT event,sum(allocated) total FROM attribution GROUP BY event) USING(event) WHERE amount!=total;
SELECT id FROM scenarios WHERE mean_loss!=landed-credit+fee+storage+finance+writeoff+residual+ecl OR cvar95<var95 OR (mode='RETAIN' AND credit!=0);
SELECT 1 WHERE (SELECT sum(amount) FROM ledger WHERE category='RECOVERED')!=-(SELECT sum(recovered) FROM claims);
