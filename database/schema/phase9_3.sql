CREATE TABLE calculations AS
SELECT v.id version,c.incident,c.po,c.mat,c.sid,c.unit,c.doc,c.original_qty,c.original_price,c.original_qty*c.original_price order_value,
 c.idle_cost,c.customer_liability,c.idle_cost+c.customer_liability gross,c.scope,c.margin_at_risk,c.supplier_potential,
 i.demand,i.other_supply,i.backlog,i.hold,i.safety,i.released,i.disrupted_gap,i.baseline_gap,i.first_gap,
 max(0,gaps.peak) incremental,
 CAST(julianday(x.eta)-julianday(c.legal_due) AS INTEGER) delay,
 r.action,r.plan,r.status,r.reasons,r.spend,r.cost,r.benefit,r.score,r.severity,
 r.option_id,s.mean_loss,s.cvar95,s.service_bp,s.residual,s.finance,s.storage,s.writeoff,s.ecl,
 p.purchase,p.freight,h.historical_orders,h.historical_late_pct,h.financial_as_of,
 a.grace,a.rate,a.cap_bp,a.notice_days,a.otif_bp,a.partial_min_pct,
 g.approved_from,g.approved_until
FROM d8.versions v JOIN (SELECT incident,max(max(0,-disrupted)-max(0,-baseline)) peak FROM src.daily GROUP BY incident) gaps USING(incident) JOIN fin.cases c USING(incident) JOIN src.inventory i USING(incident) JOIN src.incidents x USING(incident)
 JOIN d8.recommendations r ON r.version=v.id JOIN d8.supplier_context h ON h.incident=v.incident
 JOIN p4.versions a ON a.doc=c.doc LEFT JOIN fin.scenarios s ON s.id=r.option_id LEFT JOIN s6.plans p ON p.id=r.plan
 LEFT JOIN (SELECT l.plan,max(q.approved_from) approved_from,min(q.approved_until) approved_until FROM d8.option_allocations l JOIN s6.qualifications q USING(cap) GROUP BY l.plan) g ON g.plan=r.plan;
CREATE UNIQUE INDEX calc_version ON calculations(version);
CREATE TABLE daily_impact AS SELECT d.*,sum(demand) OVER(PARTITION BY incident ORDER BY day) cumulative FROM src.daily d;
CREATE TABLE what_if AS WITH changes AS (
 SELECT incident,day,'DEMAND_PLUS_10_PERCENT' kind,incremental,baseline,disrupted,(cumulative+9)/10 delta FROM daily_impact
 UNION ALL SELECT incident,day,'EXTRA_10_UNITS',incremental,baseline,disrupted,-10 FROM daily_impact),
 recalculated AS (SELECT *,max(0,max(0,delta-disrupted)-max(0,delta-baseline)) gap FROM changes)
 SELECT incident||'/1' version,kind,max(incremental) original,max(gap) hypothetical,min(CASE WHEN gap>0 THEN day END) first_gap,
 'Inventory only. Replan sourcing before quoting a cost.' limitation FROM recalculated GROUP BY incident,kind;
CREATE UNIQUE INDEX what_key ON what_if(version,kind);
CREATE TABLE repricing AS WITH candidate AS (
 SELECT b.version,b.option_id,b.status,b.action,b.cost,b.spend,b.service_bp,b.score,b.tail,d.budget,
 coalesce((p.freight+2)/5,0) delta
 FROM d8.comparisons b JOIN d8.versions v ON v.id=b.version JOIN fin.decisions d USING(incident)
 LEFT JOIN s6.plans p ON p.id=b.plan WHERE v.revision=2 AND b.action IN ('WAIT','BACKUP','SPLIT'))
 SELECT *,spend+delta new_spend,cost+delta new_cost,score+delta new_score,
 CASE WHEN status IN ('HOLD','BLOCK') THEN status WHEN spend+delta>budget THEN 'HOLD' ELSE 'REVIEW' END new_status
 FROM candidate;
CREATE TABLE revised_ranks AS SELECT *,row_number() OVER(PARTITION BY version ORDER BY new_score,new_spend,service_bp DESC,option_id) preference
 FROM repricing WHERE new_status='REVIEW';
CREATE TABLE questions(id INTEGER PRIMARY KEY,version,split,role,intent,prompt,category,level,variant,paraphrase_group);
CREATE TABLE answer_keys(id INTEGER PRIMARY KEY REFERENCES questions,expected,unit,answerability,citation,formula,prohibition);
CREATE TABLE reasoning(id REFERENCES questions,step,operation,ref,result,PRIMARY KEY(id,step));
CREATE INDEX question_version ON questions(version);
-- VALIDATE
SELECT 1 WHERE (SELECT count(*) FROM calculations)!=10081 OR (SELECT count(*) FROM what_if)!=18482 OR (SELECT count(*) FROM questions)<100000;
SELECT c.version FROM calculations c JOIN contexts x USING(version) WHERE c.gross!=x.unmitigated OR c.incremental!=x.target OR c.delay!=x.delay_days OR (x.revision=1 AND c.plan IS NOT NULL);
SELECT version FROM calculations WHERE plan IS NOT NULL AND (spend!=purchase+freight OR cost!=spend+residual+finance+storage+writeoff+ecl);
SELECT version FROM what_if JOIN contexts USING(version) WHERE original!=target OR hypothetical<0 OR (kind='EXTRA_10_UNITS' AND hypothetical>original);
SELECT id FROM questions LEFT JOIN answer_keys USING(id) WHERE answerability IS NULL OR (expected IS NULL AND answerability='FULL');
SELECT version FROM revised_ranks WHERE new_spend>budget OR new_status!='REVIEW';
PRAGMA main.foreign_key_check;
