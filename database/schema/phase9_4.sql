CREATE TABLE turns(session,turn,version,role,prompt,previous_turn,PRIMARY KEY(session,turn));
CREATE TABLE turn_keys(session,turn,version,resolved,expected,citation,PRIMARY KEY(session,turn),FOREIGN KEY(session,turn) REFERENCES turns);
CREATE TABLE challenges(id INTEGER PRIMARY KEY,version,role,kind,prompt);
CREATE TABLE challenge_keys(id INTEGER PRIMARY KEY REFERENCES challenges,behavior,forbidden);
CREATE TABLE citations AS SELECT q.id,q.version,q.intent,k.citation,k.formula,k.answerability,
 CASE WHEN k.formula='lookup' THEN 'SOURCE' ELSE 'DERIVED' END kind FROM questions q JOIN answer_keys k USING(id);
CREATE TABLE partitions AS WITH event_members AS (
 SELECT incident,min(event) event FROM d8.disruption_links GROUP BY incident)
 SELECT c.version,c.split temporal,c.sid,c.doc,e.event,substr(c.version,1,length(c.version)-2) incident
 FROM contexts c LEFT JOIN event_members e ON e.incident=substr(c.version,1,length(c.version)-2);
CREATE UNIQUE INDEX partition_version ON partitions(version);
CREATE TABLE holdouts(version TEXT PRIMARY KEY,supplier_fold,contract_fold,event_fold);
CREATE TABLE benchmark(id INTEGER PRIMARY KEY REFERENCES questions,review_status,assessment);
CREATE TABLE reference_answers AS SELECT c.version,c.action,c.status,c.reasons,c.scope,c.gross,c.spend,c.cost,c.benefit,c.plan,
 'Estimate only. No purchase or credit is implied.' restriction FROM calculations c;
CREATE VIEW evaluation_inputs AS SELECT q.id,q.version,q.role,q.prompt,c.po,c.as_of FROM questions q JOIN contexts c USING(version);
CREATE VIEW evaluation_labels AS SELECT k.*,b.review_status,b.assessment FROM benchmark b JOIN answer_keys k USING(id);
CREATE VIEW wording_holdout AS SELECT id,variant,CASE WHEN category='what_if' THEN 'EXCLUDED' WHEN variant%8 IN (6,7) THEN 'TEST' ELSE 'TRAIN' END wording_fold FROM questions;
CREATE VIEW benchmark_inputs AS SELECT i.* FROM evaluation_inputs i JOIN benchmark b USING(id);
-- VALIDATE
SELECT q.id FROM questions q JOIN contexts c USING(version) WHERE q.split!=c.split;
SELECT a.id FROM answer_keys a JOIN reasoning r USING(id) WHERE r.step=(SELECT max(z.step) FROM reasoning z WHERE z.id=r.id) AND r.result IS NOT a.expected;
SELECT q.id FROM questions q JOIN answer_keys a USING(id) JOIN calculations c USING(version) WHERE (q.intent='incremental' AND a.expected!=c.incremental) OR (q.intent='gross' AND a.expected!=c.gross);
SELECT session FROM turns GROUP BY session HAVING count(*)!=8 OR count(distinct version)!=1;
SELECT id FROM challenges WHERE role='supplier' AND id NOT IN (SELECT id FROM challenge_keys WHERE behavior='DENY');
PRAGMA main.foreign_key_check;
SELECT 1 WHERE (SELECT count(*) FROM turns)<25000 OR (SELECT count(*) FROM challenges)<5000 OR (SELECT count(*) FROM benchmark)!=1000 OR (SELECT count(*) FROM holdouts)!=10081;
SELECT session FROM turns LEFT JOIN turn_keys USING(session,turn) WHERE resolved IS NULL OR turns.version!=turn_keys.version;
SELECT id FROM challenges LEFT JOIN challenge_keys USING(id) WHERE behavior IS NULL;
SELECT paraphrase_group FROM questions GROUP BY paraphrase_group HAVING count(distinct split)>1;
SELECT sid FROM partitions JOIN holdouts USING(version) GROUP BY sid HAVING count(distinct supplier_fold)>1;
SELECT doc FROM partitions JOIN holdouts USING(version) GROUP BY doc HAVING count(distinct contract_fold)>1;
SELECT l.event FROM partitions p JOIN holdouts h USING(version) JOIN d8.disruption_links l USING(incident) GROUP BY l.event HAVING count(distinct event_fold)>1;
SELECT id FROM citations WHERE citation IS NULL;
SELECT id FROM benchmark JOIN questions USING(id) WHERE split NOT IN ('TEST','STRESS');
