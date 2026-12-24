CREATE TABLE passages(doc,kind,parent,section,page,cross_ref,title,body,known,po,sid,access,source);
INSERT INTO passages SELECT c.doc,'CONTRACT',c.doc||'/'||c.parent,c.section,c.page,c.cross_ref,c.title,c.body,c.visible_from,
 CASE WHEN c.parent='A' THEN c.title END,a.party,'INTERNAL','p4.clauses' FROM p4.clauses c JOIN p4.versions v USING(doc) JOIN p4.agreements a USING(id);
INSERT INTO passages SELECT 'email/'||m.mid,'EMAIL',m.thread,'body',NULL,m.parent,m.subject,m.body,m.day,c.po,c.sid,'INTERNAL','src.messages'
FROM d8.conversations m JOIN d8.decision_cases c USING(incident);
INSERT INTO passages SELECT 'attachment/'||a.did,'ATTACHMENT','email/'||a.mid,'body',NULL,NULL,a.kind,a.content,a.received,a.po,p.sid,'INTERNAL','src.documents'
FROM src.documents a JOIN p5.purchase_orders p USING(po);
INSERT INTO passages SELECT 'po/'||po,'ORDER',po,'header',NULL,doc,'Purchase order',printf('%s ordered %d %s of %s for %s due %s at %d paise each',po,qty,unit,mat,plant,due,paise),ordered,po,sid,'INTERNAL','p5.purchase_orders' FROM p5.purchase_orders;
INSERT INTO passages SELECT 'inventory/'||incident,'STOCK',incident,'inventory',NULL,NULL,'Inventory projection',printf('%s released %d %s of %s. Additional shortage %d.',plant,released,unit,mat,target),day,po,sid,'INTERNAL','d8.decision_cases' FROM d8.decision_cases;
INSERT INTO passages SELECT 'rfq/'||n.rfq,'QUOTE',n.version,n.revision,NULL,NULL,'Supplier quotation',
 printf('Offer for %d units at %d paise. Freight %d paise. Expires %s. Usable %s.',n.qty,n.price,n.freight,n.expires,n.usable),n.issued,c.po,t.sid,'CONFIDENTIAL','s6.quotes'
 FROM d8.negotiations n JOIN contexts c USING(version) JOIN p6.contacts t ON n.contact=t.id WHERE n.revision IS NOT NULL;
INSERT INTO passages SELECT 'policy/'||rule,'POLICY',owner,version,NULL,NULL,rule,description||' requires '||effect,'2024-01-01',NULL,NULL,'INTERNAL','d8.policies' FROM d8.policies;
INSERT INTO passages SELECT 'report/'||r.version,'REPORT',r.incident,'finance',NULL,r.option_id,'Financial recommendation',
 printf('Action %s. Approval status %s. Proposed spend %d paise. Baseline exposure %d paise.',r.action,r.status,r.spend,r.unmitigated),r.as_of,r.po,c.sid,'AUDIT','d8.recommendations' FROM d8.recommendations r JOIN contexts c USING(version);
CREATE TABLE chunks(id INTEGER PRIMARY KEY,doc,kind,parent,section,page,cross_ref,title,body,known,po,sid,access,source,sha256,tokens,vector INTEGER);
CREATE INDEX scoped ON chunks(po,known);
CREATE INDEX exact_doc ON chunks(doc,section);
CREATE INDEX by_kind ON chunks(kind);
CREATE VIRTUAL TABLE keywords USING fts5(title,body,content='chunks',content_rowid='id');
CREATE TABLE embeddings(vector INTEGER PRIMARY KEY,semantic_text,input_hash,model,dimensions);
CREATE VIEW documents AS SELECT doc,kind,source,min(known) known,count(*) passages FROM chunks GROUP BY doc,kind,source;
-- VALIDATE
SELECT 1 WHERE (SELECT count(*) FROM chunks WHERE kind='CONTRACT')!=10347 OR (SELECT count(*) FROM chunks WHERE kind='ORDER')!=59915 OR (SELECT count(*) FROM chunks WHERE kind='QUOTE')!=7986;
SELECT id FROM chunks c LEFT JOIN embeddings e USING(vector) WHERE e.dimensions IS NOT 384 OR tokens>512 OR c.known IS NULL OR length(c.sha256)!=64 OR c.body IS NULL;
SELECT c.id FROM chunks c JOIN p4.clauses x ON c.doc=x.doc AND c.section=x.section WHERE c.kind='CONTRACT' AND (x.visible_from!=c.known OR x.body!=c.body OR x.page!=c.page);
SELECT id FROM chunks WHERE kind='CONTRACT' AND section LIKE 'A.%' AND po IS NOT title;
