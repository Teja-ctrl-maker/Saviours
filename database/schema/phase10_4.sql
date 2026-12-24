CREATE TABLE configuration AS SELECT 'OFFLINE_TEMPLATE' mode,'v1' prompt_version,'Use only authorized dated evidence. Preserve unknowns and units. Never issue commitments.' instruction,NULL model,NULL tokens,NULL cost;
CREATE TABLE responses(id TEXT PRIMARY KEY REFERENCES requests(id),answer,unit,body,state,quality,verified,review);
CREATE TABLE drafts AS SELECT r.id,p.sender recipient,p.po,'DRAFT_ONLY' status,
 'Please confirm the arrival of '||p.mat||' on order '||p.po||' reported for '||p.eta||'. Our delivery deadline remains '||p.legal_due||'. '||
 CASE WHEN p.incremental>0 THEN 'Can you expedite '||p.incremental||' '||p.unit||coalesce(' by '||p.first_need,'')||'? ' ELSE '' END||
 'Please provide dispatch evidence. Schedule changes require separate approval.' body
 FROM requests r JOIN packages p USING(version) WHERE r.channel='EMAIL' AND p.authorized=1;
CREATE TABLE actions AS SELECT p.version,p.option_id proposed,a.selected,a.request,a.status simulated_status,a.snapshot,a.amount,
 e.plan simulated_plan,e.spend simulated_spend,0 execution_allowed,'OFFLINE_REPLAY' mode FROM packages p
 JOIN d8.approvals a ON a.version=p.version LEFT JOIN d8.executions e ON e.request=a.request;
CREATE VIEW executions AS SELECT t.request,t.seq,t.tool,t.depends_on,
 CASE WHEN r.role='supplier' THEN 'DENIED' WHEN t.tool='qualify' AND p.plan IS NULL THEN 'NO_ALLOCATION'
 WHEN t.tool='draft' THEN 'DRAFT_ONLY' WHEN t.tool='verify' AND a.verified=0 THEN 'REVIEW' ELSE 'REPLAYED' END status
 FROM tasks t JOIN requests r ON r.id=t.request JOIN packages p USING(version) JOIN responses a ON a.id=r.id;
CREATE TABLE reports AS SELECT p.version,p.as_of,p.po,p.mat,p.plant,p.incremental,p.first_need,p.severity,p.gross,p.scope,p.action,p.plan,p.spend,p.cost,p.benefit,p.status,p.reasons,p.doc,p.section,p.page,
 s.suppliers,s.qty,s.usable,s.expires,a.selected simulated_selection,a.simulated_status,0 execution_allowed
 FROM packages p LEFT JOIN (SELECT version,group_concat(sid) suppliers,sum(qty) qty,max(usable) usable,min(expires) expires FROM (SELECT * FROM sourcing ORDER BY version,rfq) GROUP BY version) s USING(version)
 LEFT JOIN actions a USING(version);
-- VALIDATE
SELECT 1 WHERE (SELECT count(*) FROM reports)!=10081;
SELECT version FROM reports WHERE execution_allowed OR (plan IS NOT NULL AND (suppliers IS NULL OR expires<as_of));
PRAGMA main.foreign_key_check;
SELECT 1 WHERE (SELECT count(*) FROM responses)!=242544 OR (SELECT count(*) FROM drafts)!=9241 OR (SELECT count(*) FROM actions)!=6007;
SELECT id FROM drafts WHERE recipient NOT LIKE '%.example' OR body LIKE '%paise%' OR instr(body,po)=0 OR status!='DRAFT_ONLY';
SELECT version FROM actions WHERE execution_allowed OR (simulated_spend IS NOT NULL AND (simulated_status!='APPROVED' OR simulated_spend!=amount));
SELECT a.id FROM responses a JOIN requests r USING(id) JOIN packages p USING(version) WHERE (r.role='supplier' AND (a.state!='RESTRICTED' OR a.answer!='DENY')) OR (r.channel!='CHALLENGE' AND (p.confidence<0.85 OR p.gross>85000000 OR p.status='HOLD') AND NOT a.review) OR a.quality NOT BETWEEN 0 AND 100;
SELECT id FROM responses WHERE answer IS NULL AND state='READY';
