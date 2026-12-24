CREATE TABLE tools(name TEXT PRIMARY KEY,source,permission,mode,retries,revision);
CREATE TABLE routes(intent,seq,tool REFERENCES tools,depends_on,PRIMARY KEY(intent,seq));
CREATE TABLE tasks(request REFERENCES requests(id),seq,tool REFERENCES tools,depends_on,PRIMARY KEY(request,seq));
CREATE TABLE recovery(request PRIMARY KEY REFERENCES requests(id),fault,checkpoint,attempts,outcome);
CREATE TABLE transitions(state,event,next_state,PRIMARY KEY(state,event));
INSERT INTO transitions VALUES ('RECEIVED','AUTHORIZED','PLANNED'),('RECEIVED','DENIED','RESTRICTED'),('PLANNED','START','RUNNING'),('RUNNING','TIMEOUT','RETRY'),('RETRY','RESUME','RUNNING'),('RUNNING','MISSING','INCOMPLETE'),('RUNNING','DONE','VERIFYING'),('VERIFYING','BLOCK','REVIEW'),('VERIFYING','PASS','READY');
-- VALIDATE
PRAGMA main.foreign_key_check;
SELECT 1 WHERE (SELECT count(distinct request) FROM tasks)!=242544 OR (SELECT count(*) FROM recovery)!=10081;
SELECT request FROM tasks WHERE (seq=1 AND (depends_on IS NOT NULL OR tool!='authorize')) OR (seq>1 AND depends_on IS NOT seq-1);
SELECT r.id FROM requests r JOIN tasks t ON t.request=r.id WHERE r.role='supplier' AND t.tool!='authorize';
SELECT request FROM recovery WHERE attempts>2 OR outcome NOT IN ('RESUMED','RETURN_EXISTING','REVIEW','INCOMPLETE','RESTRICTED');
