CREATE TABLE metadata(label,hashes);
CREATE TABLE users AS SELECT employee id,plant,lower(department) role,role title,start,expiry,NULL sid FROM d8.employees
 UNION ALL SELECT id,NULL,'supplier',role,start,expiry,sid FROM p6.contacts;
CREATE UNIQUE INDEX user_key ON users(id);
CREATE TABLE sessions AS SELECT x.version,x.as_of,x.split,x.po,x.sid,x.mat,x.plant,x.doc,x.revision,x.mid,x.thread,c.incident,c.contact
 FROM k.contexts x JOIN d8.decision_cases c ON c.mid=x.mid;
CREATE UNIQUE INDEX session_version ON sessions(version);
CREATE TABLE requests AS WITH incoming AS (
 SELECT 'Q'||id id,version,'QUESTION' channel,role,prompt,id ref,NULL turn FROM k.evaluation_inputs
 UNION ALL SELECT 'C'||id,version,'CHALLENGE',role,prompt,id,NULL FROM k.challenges
 UNION ALL SELECT session||'/'||turn,version,'CHAT',role,prompt,session,turn FROM k.turns
 UNION ALL SELECT 'M'||m.mid,s.version,'EMAIL','procurement',m.body,m.mid,NULL FROM sessions s JOIN src.messages m USING(mid) WHERE s.revision=1)
 SELECT i.*,s.as_of,s.split,CASE WHEN i.role='supplier' THEN s.contact ELSE s.plant||'-'||upper(substr(i.role,1,1))||substr(i.role,2)||'-0' END actor,
 i.role||'/'||s.version||'/'||channel session,digest(i.id||'/'||s.version||'/'||prompt) idempotency,
 extract_po(prompt) mentioned_po,classify(channel,prompt) intent FROM incoming i JOIN sessions s USING(version);
CREATE UNIQUE INDEX req_key ON requests(id);
CREATE UNIQUE INDEX once_only ON requests(idempotency);
CREATE INDEX by_version ON requests(version);
CREATE TABLE attachments AS SELECT r.id,a.did,a.sha256,a.received FROM requests r JOIN src.documents a ON a.mid=r.ref WHERE channel='EMAIL' AND a.received<=r.as_of;
CREATE VIEW extracted_entities AS SELECT r.id,r.intent,r.mentioned_po,s.po,s.sid,s.mat,s.plant,s.doc,r.version,r.turn,r.session,
 CASE WHEN mentioned_po IS NULL THEN 'SESSION' ELSE 'EXPLICIT' END resolution FROM requests r JOIN sessions s USING(version) WHERE channel!='CHALLENGE';
-- VALIDATE
SELECT 1 WHERE (SELECT count(*) FROM requests)!=242544 OR (SELECT count(*) FROM sessions)!=10081;
SELECT r.id FROM requests r JOIN sessions s USING(version) LEFT JOIN users u ON u.id=r.actor WHERE u.id IS NULL OR u.role!=r.role OR (r.role!='supplier' AND u.plant!=s.plant) OR r.as_of NOT BETWEEN u.start AND u.expiry OR intent='unknown' OR (mentioned_po IS NOT NULL AND mentioned_po!=s.po);
SELECT id FROM requests WHERE channel='QUESTION' AND mentioned_po IS NULL;
SELECT session FROM requests WHERE channel='CHAT' GROUP BY session HAVING count(*)!=8 OR count(distinct actor)!=1;
SELECT 1 WHERE (SELECT count(*) FROM sessions s JOIN p2.facilities f ON f.supplier_id=s.sid JOIN p5.purchase_orders o ON o.po=s.po AND o.site=f.site AND o.doc=s.doc AND o.mat=s.mat JOIN p3.materials m ON m.mat=s.mat JOIN p4.versions v ON v.doc=s.doc AND v.known<=s.as_of JOIN src.incidents i ON i.incident=s.incident AND i.mid=s.mid JOIN s6.requirements t ON t.incident=i.incident JOIN fin.cases c ON c.incident=i.incident AND t.target=c.target JOIN d8.versions b ON b.id=s.version AND b.as_of=s.as_of)!=10081;
