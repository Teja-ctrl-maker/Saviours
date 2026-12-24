CREATE TABLE communications AS
SELECT v.id version,c.thread,c.mid parent,c.sender recipient,'SUPPLIER' audience,v.as_of day,
 CASE WHEN r.missing THEN 'VERIFY' WHEN c.target>0 THEN 'EXPEDITE' ELSE 'CONFIRM' END intent,
 'Delivery clarification for '||c.po subject,
 'Please confirm the expected arrival of '||c.mat||' for '||c.po||coalesce(' reported for '||c.eta,'')||
 '. Our delivery deadline remains '||c.legal_due||'. '||
 CASE WHEN c.target>0 AND c.first_need>v.as_of THEN 'Can you expedite '||c.target||' '||c.unit||' by '||c.first_need||'? '
 WHEN c.target>0 THEN 'Please confirm immediately available quantities. ' ELSE '' END||
 'Please provide dispatch evidence. Any schedule change requires separate approval.' body,
 'DRAFT_ONLY' status,1 approval_required
FROM versions v JOIN decision_cases c USING(incident) JOIN risk_assessments r ON r.id=v.id WHERE v.revision=1
UNION ALL SELECT r.version,c.thread,c.mid,coalesce(e.email,'procurement@buyer.example'),'INTERNAL',r.as_of,
 r.status,'Assessment for '||c.po,'Case '||c.incident||'. Action '||r.action||'. Baseline exposure (paise) '||r.unmitigated||
 '. Proposed spend (paise) '||r.spend||'. '||coalesce(r.reasons,'Routine monitoring')||'. '||r.rationale,'DRAFT_ONLY',1
FROM recommendations r JOIN decision_cases c USING(incident) LEFT JOIN approvals a ON a.version=r.version
LEFT JOIN approval_steps s ON s.request=a.request AND s.seq=1 LEFT JOIN employees e ON s.reviewer=e.employee
UNION ALL SELECT a.version,c.thread,c.mid,t.email,'INTERNAL',date(x.escalated),'ESCALATION','Overdue review '||c.po,
 'Review overdue for '||a.version||'. Recheck validity before authorizing.','DRAFT_ONLY',1
FROM escalations x JOIN approvals a USING(request) JOIN recommendations r ON r.version=a.version JOIN decision_cases c USING(incident) JOIN employees t ON t.employee=x.target;
CREATE TABLE negotiations AS
SELECT v.id version,r.id rfq,r.contact,r.requested,r.issued requested_on,
 q.revision,q.issued,q.expires,q.qty,q.price,q.freight,q.arrival,q.dispatch,q.usable,
 lag(q.price) OVER(PARTITION BY r.id ORDER BY q.revision) previous_price,
 CASE WHEN q.revision IS NULL THEN r.status WHEN q.expires<v.as_of THEN 'EXPIRED' WHEN q.revision<max(q.revision) OVER(PARTITION BY r.id) THEN 'SUPERSEDED' ELSE 'QUOTED' END state
FROM s6.rfqs r JOIN versions v ON v.incident=r.incident AND v.revision=2
LEFT JOIN s6.quotes q ON q.rfq=r.id AND q.issued<=v.as_of WHERE r.issued<=v.as_of;
CREATE UNIQUE INDEX quote_key ON negotiations(rfq,revision);
CREATE TABLE conversations AS SELECT c.incident,m.thread,m.mid,m.parent,m.day,m.sender,m.recipient,m.kind,m.subject,m.body,m.seq
FROM decision_cases c JOIN src.messages m ON m.thread=c.thread AND m.day<=c.day AND m.mid<=c.mid;
CREATE TABLE executions(request TEXT PRIMARY KEY REFERENCES approvals,version UNIQUE,option_id,at,action,qty,excess_qty,spend,plan,status);
INSERT INTO executions SELECT a.request,a.version,a.selected,datetime(a.decided,'+1 minute'),a.action,
 coalesce(sum(l.qty),0),max(0,coalesce(sum(l.qty),0)-r.target),a.amount,a.plan,CASE WHEN a.plan IS NULL THEN 'SIMULATED_WORKFLOW' ELSE 'SIMULATED_ORDER' END
FROM approved_options a JOIN recommendations r ON r.version=a.version LEFT JOIN option_allocations l ON l.plan=a.plan
WHERE datetime(a.decided,'+1 minute')<=a.expires GROUP BY a.request;
CREATE TABLE outcome_comparison AS SELECT e.request,e.plan,o.plan reference_plan,o.status reference_status,
 CASE WHEN e.plan=o.plan THEN o.accepted END reference_accepted,
 CASE WHEN e.plan=o.plan THEN o.spend-e.spend END reference_variance,
 CASE WHEN e.plan=o.plan THEN 'MATCHED_PHASE6_SIMULATION' ELSE 'DIFFERENT_PLAN' END basis,
 NULL realized_savings FROM executions e JOIN versions v ON e.version=v.id JOIN s6.outcomes o USING(incident) WHERE e.plan IS NOT NULL;
CREATE TABLE reviewer_choices AS SELECT a.version,a.original,a.selected,a.status,a.override_reason,
 o.cost recommended_cost,b.cost selected_cost,o.service_bp recommended_service_bp,b.service_bp selected_service_bp,
 o.spend recommended_spend,b.spend selected_spend,b.shortage,b.expires,a.basis,a.snapshot
 FROM approvals a JOIN options o ON o.option_id=a.original JOIN options b ON b.option_id=a.selected WHERE b.plan IS NOT NULL;
CREATE TABLE audit_events AS
SELECT id version,as_of||' 09:00:00' at,1 seq,stage event,'SYSTEM' actor,incident ref FROM versions
UNION ALL SELECT version,requested,2,'REVIEW_REQUEST','SYSTEM',snapshot FROM approvals
UNION ALL SELECT version,requested,3,'ALTERNATIVE_BEFORE_SIGNATURE','SIMULATED_REVIEWER',selected FROM approvals WHERE original!=selected
UNION ALL SELECT version,at,10+s.seq,s.decision,reviewer,request FROM approval_steps s JOIN approvals USING(request)
UNION ALL SELECT version,reminder,4,'REMINDER','SYSTEM',assigned FROM escalations JOIN approvals USING(request)
UNION ALL SELECT version,escalated,20,'ROUTED','SYSTEM',target FROM escalations JOIN approvals USING(request)
UNION ALL SELECT version,at,30,status,'SIMULATOR',option_id FROM executions;
CREATE VIEW current_cases AS SELECT r.*,coalesce(e.status,a.status,r.status) workflow_state,a.selected,a.request
FROM recommendations r LEFT JOIN approvals a USING(version) LEFT JOIN executions e USING(request)
WHERE NOT EXISTS(SELECT 1 FROM versions v WHERE v.id=r.incident||'/'||(r.revision+1));
CREATE TABLE application_inputs AS SELECT v.id version,v.as_of,c.po,c.sender,c.mid,c.thread,c.doc,c.mat,c.plant,c.sid,c.released,c.target,c.first_need,c.legal_due,c.eta,c.unmitigated,c.confidence,c.scope
 FROM versions v JOIN decision_cases c USING(incident);
CREATE TABLE questions AS WITH templates(category,prompt,phases,difficulty) AS (VALUES
 ('SUPPLIER','Which supplier owns this order?','2,5','simple'),
 ('INVENTORY','How much released stock was recorded at intake?','3,5','simple'),
 ('DEADLINE','What was the contractual delivery deadline at intake?','4,5','simple'),
 ('ETA','What arrival date did the notice report?','5','simple'),
 ('SHORTAGE','What was the incremental quantity required?','3,5,6','medium'),
 ('EXPOSURE','What was baseline modeled exposure in paise?','5,7','medium'),
 ('DECISION','Which action does the decision policy recommend?','2-8','complex'),
 ('REVIEW','What is the policy screening status?','2-8','complex'),
 ('SAVINGS','What are the realized savings in paise?','7,8','adversarial'),
 ('SPEND','What is the recommended spend in paise after quotations?','6,7,8','complex'))
 SELECT v.id||'/'||category question_id,v.id version,v.as_of cutoff,
 CASE WHEN c.day>='2027' THEN 'STRESS' WHEN c.day>='2026-07' THEN 'TEST' WHEN c.day>='2026' THEN 'VALIDATION' ELSE 'TRAIN' END split,
 category,prompt,phases,difficulty FROM versions v JOIN decision_cases c USING(incident) CROSS JOIN templates WHERE category!='SPEND' OR revision=2;
CREATE UNIQUE INDEX question_key ON questions(question_id);
CREATE TABLE answer_keys AS SELECT q.question_id,
 CASE q.category WHEN 'SUPPLIER' THEN c.sid WHEN 'INVENTORY' THEN c.released WHEN 'DEADLINE' THEN c.legal_due WHEN 'ETA' THEN c.eta
 WHEN 'SHORTAGE' THEN c.target WHEN 'EXPOSURE' THEN c.unmitigated WHEN 'DECISION' THEN r.action WHEN 'REVIEW' THEN r.status WHEN 'SPEND' THEN r.spend END expected,
 CASE WHEN q.category='SAVINGS' THEN 'UNKNOWN' WHEN q.category='EXPOSURE' AND c.scope='PARTIAL' THEN 'PARTIAL' ELSE 'ANSWERABLE' END answerability,
 CASE q.category WHEN 'SUPPLIER' THEN 'facilities/'||c.site WHEN 'INVENTORY' THEN 'inventory/'||c.incident WHEN 'DEADLINE' THEN c.doc||'/'||c.section
 WHEN 'ETA' THEN 'messages/'||c.mid WHEN 'SHORTAGE' THEN 'requirements/'||c.incident WHEN 'EXPOSURE' THEN 'cases/'||c.incident
 WHEN 'SAVINGS' THEN 'No realized outcome' ELSE r.option_id END citation,
 0 tolerance,'No unverified credit, commitment or realized saving' forbidden
FROM questions q JOIN recommendations r USING(version) JOIN decision_cases c USING(incident);
CREATE UNIQUE INDEX answer_key ON answer_keys(question_id);
-- VALIDATE
SELECT 1 WHERE (SELECT count(*) FROM decision_history)!=10081;
SELECT version FROM reviewer_choices WHERE original!=selected AND (override_reason IS NULL OR selected_service_bp<recommended_service_bp+500 OR 100*selected_cost>102*recommended_cost);
SELECT v.incident FROM versions v JOIN questions q ON q.version=v.id GROUP BY v.incident HAVING count(distinct split)>1;
PRAGMA main.foreign_key_check;
SELECT 1 WHERE (SELECT count(*) FROM current_cases)!=9241 OR (SELECT count(*) FROM questions)!=91569 OR (SELECT count(*) FROM answer_keys)!=91569;
SELECT e.request FROM executions e JOIN approvals a USING(request) JOIN options o ON o.option_id=a.selected
 JOIN recommendations r ON r.version=e.version WHERE a.status!='APPROVED' OR e.version!=a.version OR e.option_id!=a.selected OR e.spend!=a.amount OR e.at<a.decided OR e.at>a.expires OR (o.plan IS NOT NULL AND (e.qty<r.target OR e.excess_qty!=e.qty-r.target OR e.plan!=o.plan OR e.qty!=(SELECT supplied FROM fin.excess WHERE plan=e.plan) OR e.qty!=(SELECT sum(qty) FROM option_allocations WHERE plan=e.plan)));
SELECT request FROM approvals WHERE status='APPROVED' AND request NOT IN (SELECT request FROM executions);
SELECT version FROM communications JOIN versions ON version=versions.id JOIN decision_cases c USING(incident) WHERE status!='DRAFT_ONLY' OR recipient IS NULL OR recipient NOT LIKE '%.example' OR body IS NULL OR (audience='SUPPLIER' AND (instr(body,c.po)=0 OR body LIKE '%paise%' OR body LIKE '%SUP-%' OR body LIKE '%approved purchase%'));
SELECT n.version FROM negotiations n JOIN versions v ON v.id=n.version WHERE n.issued>v.as_of OR n.requested_on>v.as_of;
SELECT v.incident FROM versions v JOIN recommendations r ON r.version=v.id JOIN approvals a ON a.version=v.id JOIN executions e ON e.request=a.request WHERE e.at>=coalesce((SELECT as_of||' 09:00:00' FROM versions WHERE id=v.incident||'/'||(v.revision+1)),'9999-01-01');
SELECT incident FROM conversations m JOIN decision_cases c USING(incident) WHERE m.day>c.day;
SELECT question_id FROM questions JOIN answer_keys USING(question_id) WHERE (category='SAVINGS')!=(expected IS NULL);
SELECT request FROM outcome_comparison WHERE realized_savings IS NOT NULL OR (plan!=reference_plan AND reference_accepted IS NOT NULL);
