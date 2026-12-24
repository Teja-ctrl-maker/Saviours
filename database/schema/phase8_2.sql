CREATE TABLE actions(code TEXT PRIMARY KEY,owner,prerequisite);
INSERT INTO actions VALUES
('MONITOR','Procurement','verified notice'),('CLARIFY','Procurement','missing evidence'),
('EXPEDITE','Logistics','dispatch confirmation'),('PARTIAL','Procurement','firm partial offer'),
('TRANSFER','Inventory','transfer reservation'),('BACKUP','Procurement','qualified quote'),
('SPLIT','Procurement','multiple qualified allocations'),('RESCHEDULE','Production','line availability'),
('SUBSTITUTE','Engineering','approved specification'),('AMEND','Legal','signed amendment'),
('CLAIM','Legal','claim review'),('REDUCE','Legal','reduction right'),('CANCEL','Legal','cancellation right'),
('ESCALATE','Management','review trigger'),('NOTIFY','Customer service','disclosure approval'),
('COMBINED','Operations','compatible plan'),('WAIT','Procurement','baseline'),('REQUEST_QUOTES','Procurement','shortage');
CREATE TABLE policies(rule TEXT PRIMARY KEY,effect,owner,description,version DEFAULT 1);
INSERT INTO policies(rule,effect,owner,description) VALUES
('EXPOSURE','REVIEW','Finance','Exposure above 85000000 paise'),('CONFIDENCE','REVIEW','Procurement','Confidence below 0.85'),
('UNQUALIFIED','BLOCK','Quality','Qualification or site invalid'),('CAPACITY','BLOCK','Procurement','Incomplete coverage or invalid lot'),
('BUDGET','HOLD','Finance','Spend exceeds budget'),('RIGHTS','BLOCK','Legal','Unverified original order changes'),
('SUBSTITUTE','REVIEW','Engineering','Material change'),('AMENDMENT','REVIEW','Legal','Contract change'),
('EVIDENCE','HOLD','Procurement','Incomplete evidence'),('CONSENT','REVIEW','Procurement','Purchase commitment'),
('INCOMPLETE_COST','HOLD','Finance','Partial estimate'),('QUOTE','BLOCK','Procurement','Offer unavailable or expired'),
('FIN_REVIEW','REVIEW','Finance','Financial review flag'),('URGENT','REVIEW','Operations','High severity or imminent shortage'),
('STALE','HOLD','Production','Need date passed'),('SOURCING','REVIEW','Procurement','Review service risk');
CREATE TABLE option_allocations AS
SELECT a.plan,a.rfq,r.incident,q.sid,q.site,a.qty,a.price,a.freight,a.stock,a.production,a.usable,
 b.issued,b.expires,b.arrival,r.contact,r.cap,
 (q.status='ISSUED' AND q.mat=c.mat AND q.plant=c.plant AND q.sid!=c.sid AND k.eligible=1
 AND d.day BETWEEN q.approved_from AND q.approved_until AND a.usable BETWEEN q.valid_from AND q.valid_to) qualified,
 (a.qty>=q.moq AND a.qty%q.pack=0 AND a.qty<=b.qty AND a.qty=a.stock+a.production AND a.stock<=k.atp AND a.production<=k.ctp) capacity_ok,
 (d.day BETWEEN b.issued AND b.expires AND b.price=a.price AND b.usable=a.usable AND b.freight=a.freight) quote_ok
FROM s6.allocations a JOIN s6.rfqs r ON r.id=a.rfq JOIN s6.quotes b ON b.rfq=r.id AND b.revision=2
JOIN s6.qualifications q ON q.cap=r.cap JOIN s6.candidates k ON k.cap=r.cap AND k.incident=r.incident
JOIN s6.decisions d ON d.incident=r.incident JOIN decision_cases c ON c.incident=r.incident;
CREATE UNIQUE INDEX alloc_key ON option_allocations(plan,rfq);
CREATE TABLE options AS WITH lines AS (SELECT plan,count(*) n,min(qualified) qualified,min(capacity_ok) capacity_ok,
 min(quote_ok) quote_ok,min(expires) expires FROM option_allocations GROUP BY plan)
SELECT v.id version,s.id option_id,s.plan,
 CASE WHEN s.mode='WAIT' THEN 'WAIT' WHEN s.mode='CANCEL' THEN 'CANCEL' WHEN s.mode='REDUCE_HALF' THEN 'REDUCE'
 WHEN n>1 THEN 'SPLIT' ELSE 'BACKUP' END action,s.landed spend,s.mean_loss cost,s.cvar95 tail,s.service_bp,
 s.scope,s.residual,coalesce(p.unmet,c.target) shortage,l.expires,l.qualified,l.capacity_ok,l.quote_ok,
 c.unmitigated-s.mean_loss benefit,rank.score,rank.position
FROM fin.scenarios s JOIN versions v ON v.incident=s.incident AND v.revision=2 JOIN decision_cases c ON c.incident=v.incident
LEFT JOIN s6.plans p ON p.id=s.plan LEFT JOIN lines l ON l.plan=s.plan
LEFT JOIN fin.rankings rank ON rank.id=s.id AND rank.weight=50 WHERE s.mode!='UNDISRUPTED'
UNION ALL SELECT v.id,v.id||'/initial',NULL,CASE WHEN r.missing THEN 'CLARIFY' WHEN c.target>0 THEN 'REQUEST_QUOTES' ELSE 'MONITOR' END,
0,CASE WHEN c.target=0 THEN c.unmitigated END,NULL,NULL,c.scope,NULL,c.target,NULL,NULL,NULL,NULL,NULL,NULL,1
FROM versions v JOIN decision_cases c USING(incident) JOIN risk_assessments r ON r.id=v.id WHERE revision=1;
CREATE UNIQUE INDEX opt_key ON options(option_id);
CREATE INDEX opt_version ON options(version);
CREATE TABLE policy_results AS
SELECT o.option_id,p.rule,p.effect FROM options o JOIN versions v ON v.id=o.version JOIN risk_assessments r ON r.id=v.id
JOIN decision_cases c ON c.incident=v.incident JOIN fin.decisions f ON f.incident=c.incident CROSS JOIN policies p
WHERE CASE p.rule
 WHEN 'EXPOSURE' THEN c.unmitigated>85000000 WHEN 'CONFIDENCE' THEN c.confidence<0.85
 WHEN 'UNQUALIFIED' THEN o.plan IS NOT NULL AND o.qualified IS NOT 1
 WHEN 'CAPACITY' THEN o.plan IS NOT NULL AND (o.shortage>0 OR o.capacity_ok IS NOT 1)
 WHEN 'BUDGET' THEN o.spend>f.budget WHEN 'RIGHTS' THEN o.action IN ('REDUCE','CANCEL')
 WHEN 'SUBSTITUTE' THEN o.action='SUBSTITUTE' WHEN 'AMENDMENT' THEN c.confidence_reason LIKE '%AMENDMENT%'
 WHEN 'EVIDENCE' THEN r.missing WHEN 'CONSENT' THEN o.action IN ('BACKUP','SPLIT')
 WHEN 'INCOMPLETE_COST' THEN o.scope='PARTIAL'
 WHEN 'QUOTE' THEN o.plan IS NOT NULL AND o.quote_ok IS NOT 1
 WHEN 'FIN_REVIEW' THEN (v.revision=2 OR c.target=0) AND f.status!='SCREENED'
 WHEN 'URGENT' THEN r.score>=60 OR r.days_left<=1
 WHEN 'STALE' THEN r.days_left<0 WHEN 'SOURCING' THEN c.target>0 END;
CREATE UNIQUE INDEX result_key ON policy_results(option_id,rule);
CREATE TABLE comparisons AS WITH flags AS (SELECT option_id,max(effect='BLOCK') blocked,max(effect='HOLD') held,
 group_concat(rule,',') reasons FROM (SELECT * FROM policy_results ORDER BY option_id,rule) GROUP BY option_id)
SELECT o.*,CASE WHEN blocked THEN 'BLOCK' WHEN held THEN 'HOLD' WHEN reasons IS NOT NULL THEN 'REVIEW' ELSE 'SCREENED' END status,
 reasons,row_number() OVER(PARTITION BY version ORDER BY coalesce(blocked,0),coalesce(held,0),position IS NULL,position,option_id) preference
FROM options o LEFT JOIN flags USING(option_id);
CREATE UNIQUE INDEX comparison_key ON comparisons(option_id);
CREATE UNIQUE INDEX compared ON comparisons(version,preference);
CREATE TABLE recommendations AS SELECT v.incident,v.id version,v.revision,v.as_of,c.po,c.plant,c.doc,c.target,c.unmitigated,
 o.option_id,o.action,o.plan,o.spend,o.cost,CASE WHEN o.scope='MODELED' AND o.status!='HOLD' THEN o.benefit END benefit,
 o.shortage,o.expires,o.status,o.reasons,r.severity,r.score,c.confidence,
 CASE WHEN v.revision=2 THEN f.scenario END finance_reference,
 CASE WHEN o.status='HOLD' THEN 'Resolve outstanding evidence or constraints'
 WHEN v.revision=1 THEN 'Intake assessment before quotation'
 ELSE 'Best eligible Phase 7 mean and tail rank' END rationale
FROM versions v JOIN comparisons o ON o.version=v.id AND o.preference=1 JOIN decision_cases c USING(incident)
JOIN risk_assessments r ON r.id=v.id JOIN fin.decisions f ON f.incident=v.incident;
CREATE UNIQUE INDEX rec_key ON recommendations(version);
CREATE TABLE additional_actions AS SELECT v.id version,a.action,a.source,a.qty,a.days,a.cost,a.reason,'INSUFFICIENT_DATA' eligibility
FROM s6.alternatives a JOIN versions v USING(incident) WHERE revision=2 AND a.action!='WAIT';
CREATE TABLE decision_history AS SELECT v.id version,o.action intake_strategy,
 CASE WHEN v.revision=2 THEN d.plan END sourcing_reference,r.finance_reference,r.option_id policy_option
 FROM versions v JOIN recommendations r ON r.version=v.id JOIN src.options o ON o.incident=v.incident AND o.chosen=1
 LEFT JOIN s6.decisions d ON d.incident=v.incident;
-- VALIDATE
SELECT 1 WHERE (SELECT count(*) FROM recommendations)!=10081 OR (SELECT count(*) FROM options)!=20161 OR (SELECT count(*) FROM option_allocations)!=(SELECT count(*) FROM s6.allocations);
SELECT version FROM recommendations WHERE status='BLOCK' OR action IN ('REDUCE','CANCEL') OR (revision=1 AND (plan IS NOT NULL OR finance_reference IS NOT NULL));
SELECT version FROM comparisons WHERE plan IS NOT NULL AND status!='BLOCK' AND (qualified IS NOT 1 OR capacity_ok IS NOT 1 OR quote_ok IS NOT 1 OR shortage!=0);
SELECT o.option_id FROM options o JOIN fin.scenarios s ON s.id=o.option_id WHERE o.cost!=s.mean_loss OR o.spend!=s.landed;
SELECT o.plan FROM options o JOIN (SELECT plan,sum(qty*price+freight) total FROM option_allocations GROUP BY plan) a USING(plan) WHERE o.spend!=a.total;
SELECT r.version FROM recommendations r JOIN risk_assessments a ON a.id=r.version WHERE a.mandatory AND r.status='SCREENED';
SELECT 1 WHERE NOT EXISTS(SELECT 1 FROM recommendations WHERE action IN ('BACKUP','SPLIT') AND status='REVIEW');
