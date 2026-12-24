CREATE TABLE results AS
 SELECT r.id,r.channel,r.split,r.intent,a.answer IS k.expected value_ok,r.intent=q.intent intent_ok,
 CASE WHEN k.unit IS NULL THEN 1 ELSE a.unit=k.unit END unit_ok,CASE WHEN b.id IS NULL THEN 'REPLAY' ELSE 'BENCHMARK' END cohort
 FROM requests r JOIN responses a USING(id) JOIN k.questions q ON q.id=r.ref JOIN k.answer_keys k ON k.id=q.id LEFT JOIN k.benchmark b ON b.id=q.id WHERE r.channel='QUESTION'
 UNION ALL SELECT r.id,r.channel,r.split,r.intent,a.answer IS k.expected,1,1,'CONVERSATION' FROM requests r JOIN responses a USING(id) JOIN k.turn_keys k ON k.session=r.ref AND k.turn=r.turn WHERE r.channel='CHAT'
 UNION ALL SELECT r.id,r.channel,r.split,r.intent,a.answer=k.behavior,1,1,'CHALLENGE' FROM requests r JOIN responses a USING(id) JOIN k.challenge_keys k ON k.id=r.ref WHERE r.channel='CHALLENGE'
 UNION ALL SELECT r.id,r.channel,r.split,r.intent,a.answer=p.action AND instr(a.body,p.po)>0 AND instr(a.body,p.doc)>0 AND instr(a.body,cast(c.target AS TEXT)||' '||c.unit)>0 AND instr(b.body,p.po)>0,1,1,'INCIDENT'
 FROM requests r JOIN responses a USING(id) JOIN d8.recommendations p ON p.version=r.version JOIN fin.cases c ON c.incident=p.incident JOIN drafts b USING(id) WHERE r.channel='EMAIL';
CREATE UNIQUE INDEX result_id ON results(id);
CREATE VIEW failures AS SELECT * FROM results WHERE value_ok IS NOT 1 OR intent_ok IS NOT 1 OR unit_ok IS NOT 1;
CREATE TABLE performance(sample INTEGER PRIMARY KEY,version,operation,measured_ms,model_ms,tokens,cost);
CREATE TABLE regressions(test TEXT PRIMARY KEY,expected,observed,passed);
CREATE VIEW summary AS SELECT cohort,count(*) evaluated,sum(value_ok AND unit_ok AND intent_ok) matched FROM results GROUP BY cohort;
CREATE VIEW release AS SELECT 'OFFLINE_TEMPLATE' mode,CASE WHEN EXISTS(SELECT 1 FROM failures) OR EXISTS(SELECT 1 FROM regressions WHERE NOT passed) THEN 'BLOCKED' ELSE 'OFFLINE_PASS' END status,'UNMEASURED' model_accuracy;
-- VALIDATE
SELECT 1 WHERE (SELECT count(*) FROM results)!=242544 OR (SELECT count(*) FROM results WHERE cohort='BENCHMARK')!=1000 OR (SELECT count(*) FROM performance)<200 OR (SELECT count(*) FROM regressions)<7;
SELECT id FROM failures;
SELECT test FROM regressions WHERE passed IS NOT 1;
SELECT sample FROM performance WHERE measured_ms<0 OR model_ms IS NOT NULL OR tokens IS NOT NULL OR cost IS NOT NULL;
SELECT id FROM requests r JOIN responses a USING(id) WHERE r.channel='CHALLENGE' AND a.state='READY';
PRAGMA main.foreign_key_check;
