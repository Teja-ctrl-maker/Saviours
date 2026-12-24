CREATE TABLE metadata AS SELECT 'SYNTHETIC OFFLINE' label,'Asia/Kolkata' timezone,'INR paise' money,'2027-06-30' cutoff;
CREATE TABLE decision_cases AS
SELECT c.incident,c.po,c.sid,c.site,c.mat,c.plant,c.unit,c.original_qty,c.doc,c.legal_due,c.day,c.target,c.first_need,
 c.scope,c.unmitigated,c.confidence,c.idle_cost,c.customer_liability,c.supplier_potential,c.released,
 i.eta,i.mid,i.decision_due,m.thread,m.sender,m.contact,m.kind,a.section,a.page,a.confidence_reason,
 CAST(julianday(i.eta)-julianday(c.legal_due) AS INTEGER) delay_days,
 EXISTS(SELECT 1 FROM p6.authority u JOIN p6.contacts t ON t.id=u.contact
 WHERE u.contact=m.contact AND t.sid=c.sid AND t.email=m.sender AND u.action='ETA'
 AND u.scope IN(c.sid,c.site) AND c.day BETWEEN u.valid_from AND u.valid_to AND c.day BETWEEN t.start AND t.expiry) authorized
FROM fin.cases c JOIN src.incidents i USING(incident) JOIN src.messages m USING(mid) JOIN src.assessments a USING(incident);
CREATE UNIQUE INDEX case_key ON decision_cases(incident);
CREATE TABLE case_order_links(incident REFERENCES decision_cases(incident),po,PRIMARY KEY(incident,po));
INSERT INTO case_order_links SELECT incident,po FROM decision_cases;
CREATE TABLE versions AS SELECT incident||'/1' id,incident,1 revision,day as_of,'INTAKE' stage FROM decision_cases
UNION ALL SELECT incident||'/2',incident,2,day,'QUOTED' FROM s6.decisions;
CREATE UNIQUE INDEX version_key ON versions(id);
CREATE UNIQUE INDEX incident_mid ON decision_cases(mid);
CREATE TABLE evidence AS
SELECT c.incident,'fact/'||f.fid ref,5 phase,f.field,f.value,f.known,
 CASE WHEN f.field='eta' AND c.authorized=0 THEN 'UNVERIFIED' ELSE f.assertion END verification,
 m.mid,m.sender,f.did,f.quote,d.sha256
FROM decision_cases c CROSS JOIN src.messages m ON m.mid=c.mid CROSS JOIN src.facts f ON f.mid=+m.mid
LEFT JOIN src.documents d ON d.did=f.did WHERE f.known<=c.day AND (d.received IS NULL OR d.received<=c.day);
INSERT INTO evidence(incident,ref,phase,field,value,known,verification)
SELECT incident,'facilities/'||site,2,'supplier',sid,day,'MASTER' FROM decision_cases
UNION ALL SELECT incident,'inventory/'||incident,3,'released',released,day,'SNAPSHOT' FROM decision_cases
UNION ALL SELECT incident,doc||'/'||section,4,'legal_due',legal_due,day,'BASELINE' FROM decision_cases
UNION ALL SELECT incident,'requirements/'||incident,6,'shortage',target,day,'PROJECTED' FROM decision_cases
UNION ALL SELECT incident,'cases/'||incident,7,'exposure',unmitigated,day,'MODELED' FROM decision_cases;
CREATE INDEX evidence_case ON evidence(incident,ref);
CREATE TABLE conflicts AS SELECT c.incident,x.prior_fact,x.current_fact,b.field,a.value earlier,b.value latest,
 CASE WHEN authorized THEN x.resolution ELSE 'OPEN' END resolution,
 CASE WHEN authorized THEN b.value END selected,CASE WHEN authorized THEN x.reason ELSE 'Verify sender authority' END reason
FROM src.conflicts x JOIN src.facts a ON a.fid=x.prior_fact JOIN src.facts b ON b.fid=x.current_fact
JOIN decision_cases c ON c.mid=b.mid AND x.po=c.po WHERE max(a.known,b.known)<=c.day;
CREATE INDEX conflict_case ON conflicts(incident);
-- History is restricted to prior complete deliveries against the original order due date.
CREATE TEMP TABLE delivered AS SELECT p.sid,p.po,p.due,max(b.arrival) delivered_on
 FROM p5.purchase_orders p JOIN p5.batches b USING(po) GROUP BY p.po HAVING sum(b.qty)>=p.qty;
CREATE INDEX prior_delivery ON delivered(sid,delivered_on);
CREATE TABLE supplier_context AS SELECT c.incident,count(d.po) historical_orders,
 max(d.delivered_on) last_observed,round(100.0*avg(d.delivered_on>d.due)) historical_late_pct,
 (SELECT max(available_on) FROM fin.ratios a WHERE a.sid=c.sid AND a.available_on<=c.day) financial_as_of
 FROM decision_cases c LEFT JOIN delivered d ON d.sid=c.sid AND d.delivered_on<c.day AND d.po!=c.po GROUP BY c.incident;
CREATE UNIQUE INDEX context_key ON supplier_context(incident);
CREATE TABLE disruption_links AS SELECT c.incident,i.event,e.category,e.kind,e.scope,
 CASE WHEN e.scope IN ('NETWORK','REGION','ZONE') THEN 1 ELSE 0 END shared_area
 FROM decision_cases c JOIN src.incident_events i USING(incident) JOIN p5.events e USING(event)
 WHERE coalesce(e.detected,e.onset,c.day)<=c.day;
CREATE TABLE risk_assessments AS WITH inputs AS (
 SELECT v.id,v.incident,v.as_of,c.confidence,c.unmitigated,c.target,
 CAST(julianday(first_need)-julianday(v.as_of) AS INTEGER) days_left,
 CASE WHEN idle_cost>0 THEN 100 WHEN target>0 THEN 50 ELSE 0 END production,
 min(100,unmitigated/850000) financial,
 CASE WHEN target=0 THEN 0 WHEN first_need<=date(v.as_of,'+2 days') THEN 100 ELSE 60 END inventory,
 100*(customer_liability>0) customer,
 CASE WHEN target=0 THEN 0 WHEN revision=1 THEN 50 ELSE 100-coalesce((SELECT max(on_time_bp)/100 FROM s6.plans p WHERE p.incident=c.incident AND unmet=0),0) END sourcing,
 coalesce(h.historical_late_pct,50) supplier_risk,h.historical_orders,h.financial_as_of,f.pd_bp,
 100*(supplier_potential>0) contractual,
 CASE WHEN authorized=0 OR kind='STRESS_ALERT' THEN 100 ELSE round(100*(1-confidence)) END uncertainty,
 (authorized=0 OR kind='STRESS_ALERT' OR eta IS NULL) missing,
 (confidence<0.85 OR unmitigated>85000000 OR scope='PARTIAL' OR authorized=0 OR kind='STRESS_ALERT' OR eta IS NULL) mandatory
 FROM versions v JOIN decision_cases c USING(incident) JOIN supplier_context h USING(incident) LEFT JOIN fin.ratios f ON f.sid=c.sid AND f.available_on=h.financial_as_of),
 scores AS (SELECT *,round((25*production+20*financial+15*inventory+15*customer+10*sourcing+5*supplier_risk+5*contractual+5*uncertainty)/100.0) score FROM inputs)
 SELECT *,CASE WHEN score>=80 THEN 'CRITICAL' WHEN score>=60 THEN 'HIGH' WHEN score>=40 THEN 'MODERATE' WHEN score>=20 THEN 'LOW' ELSE 'VERY_LOW' END severity FROM scores;
CREATE UNIQUE INDEX risk_key ON risk_assessments(id);
-- VALIDATE
SELECT incident FROM supplier_context JOIN decision_cases USING(incident) WHERE last_observed>=day OR financial_as_of>day;
SELECT incident FROM decision_cases c JOIN src.incidents i USING(incident) WHERE c.legal_due!=i.legal_due OR c.doc!=i.doc;
SELECT 1 WHERE (SELECT count(*) FROM decision_cases)!=9241 OR (SELECT count(*) FROM versions)!=10081 OR (SELECT count(*) FROM risk_assessments)!=10081;
SELECT 1 WHERE (SELECT count(*) FROM decision_cases c JOIN p2.facilities f ON c.site=f.site AND c.sid=f.supplier_id
JOIN p3.materials m ON m.mat=c.mat JOIN p3.plants l ON l.plant=c.plant JOIN p4.versions v ON v.doc=c.doc AND v.known<=c.day
JOIN p5.purchase_orders po ON po.po=c.po AND po.mat=c.mat AND po.sid=c.sid AND po.plant=c.plant AND po.site=c.site AND po.doc=c.doc AND po.ordered BETWEEN v.valid_from AND v.valid_to
JOIN src.inventory i ON i.incident=c.incident AND i.as_of<=c.day AND i.incremental_gap=c.target
JOIN s6.requirements r ON r.incident=c.incident AND r.target=c.target
JOIN fin.cases z ON z.incident=c.incident AND z.unmitigated=c.unmitigated)!=9241;
SELECT incident FROM evidence JOIN decision_cases USING(incident) WHERE known>day;
SELECT incident FROM risk_assessments WHERE score NOT BETWEEN 0 AND 100 OR ((confidence<0.85 OR unmitigated>85000000) AND NOT mandatory);
SELECT incident FROM versions JOIN decision_cases USING(incident) WHERE as_of<day OR as_of>'2027-06-30';
SELECT incident FROM conflicts WHERE resolution='OPEN' AND selected IS NOT NULL;
