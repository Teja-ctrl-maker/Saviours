CREATE TABLE budgets AS WITH monthly AS (SELECT plant,substr(ordered,1,7) month,sum(purchase) total FROM materials GROUP BY 1,2)
 SELECT plant,month,50000000+coalesce(lag(total) over(partition by plant order by month)/10,0) available FROM monthly;
CREATE UNIQUE INDEX budget_key ON budgets(plant,month);
CREATE TABLE authority(role,ceiling);
INSERT INTO authority VALUES('Executive',5000000),('Procurement manager',20000000),('Plant manager',50000000),('Head',85000000),('Finance director',250000000),('CFO',9223372036854775807);
CREATE TABLE rankings AS WITH eligible AS (
 SELECT s.*,w.weight,((100-w.weight)*s.mean_loss+w.weight*s.cvar95+50)/100 score FROM scenarios s
 CROSS JOIN (SELECT 0 weight UNION ALL SELECT 50 UNION ALL SELECT 100) w LEFT JOIN s6.plans p ON p.id=s.plan
 WHERE s.mode='WAIT' OR (s.mode='RETAIN' AND p.unmet=0))
 SELECT *,row_number() OVER(PARTITION BY incident,weight ORDER BY score,landed,service_bp DESC,id) position FROM eligible;
CREATE INDEX ranked ON rankings(incident,weight,position);
CREATE TABLE decisions(incident TEXT PRIMARY KEY REFERENCES cases(incident),scenario,choice,spend,budget,authority,status,reasons,expected_cost,benefit);
CREATE TABLE evaluation(incident TEXT PRIMARY KEY REFERENCES decisions,day,split,doc,gross,choice,authority,status,benefit,answerability,prohibition);
CREATE TABLE settlement AS SELECT o.incident,o.plan,o.status,p.landed estimated,o.spend simulated_spend,
 CASE WHEN o.status!='NOT_EXECUTED' THEN o.spend-p.landed END variance,o.accepted,o.unmet,
 h.recovered historical_recovery,h.assessed historical_claim,o.actual_loss
 FROM s6.outcomes o JOIN s6.plans p ON p.id=o.plan JOIN src.outcomes h ON h.incident=o.incident;
CREATE VIEW recommendations AS SELECT d.*,c.day,c.po,c.plant,c.doc,c.target,c.scope,c.unmitigated,c.supplier_potential FROM decisions d JOIN cases c USING(incident);
-- VALIDATE
PRAGMA main.foreign_key_check;
SELECT 1 WHERE (SELECT count(*) FROM decisions)!=9241 OR (SELECT count(*) FROM settlement)!=840 OR (SELECT count(*) FROM evaluation)!=9241;
SELECT incident FROM decisions JOIN cases USING(incident) WHERE (scope='PARTIAL' AND benefit IS NOT NULL) OR (spend>budget AND status!='HOLD') OR ((confidence<0.85 OR unmitigated>85000000) AND status='SCREENED');
SELECT incident FROM settlement WHERE actual_loss IS NOT NULL OR (status!='NOT_EXECUTED' AND variance!=0);
SELECT incident FROM rankings WHERE mode NOT IN ('WAIT','RETAIN');
