CREATE TABLE balances AS WITH days AS (
 SELECT *,sum(demand) OVER(PARTITION BY incident ORDER BY day) cumulative FROM src.daily),
 variants AS (SELECT *, (cumulative+9)/10 extra FROM days)
 SELECT incident,
 max(max(0,max(0,-disrupted)-max(0,-baseline))) incremental,
 max(max(0,max(0,extra-disrupted)-max(0,extra-baseline))) surge,
 max(max(0,max(0,-10-disrupted)-max(0,-10-baseline))) buffer FROM variants GROUP BY incident;
CREATE UNIQUE INDEX balance_key ON balances(incident);
CREATE TABLE packages AS SELECT s.*,o.site,o.qty original_qty,o.paise original_price,o.qty*o.paise order_value,m.unit,
 i.legal_due,i.eta,cast(julianday(i.eta)-julianday(i.legal_due) AS INTEGER) delay,
 a.grace,a.rate,a.cap_bp,a.notice_days,a.otif_bp,a.partial_min_pct,
 inv.released,inv.demand,inv.other_supply,inv.backlog,inv.hold,inv.safety,inv.disrupted_gap,inv.baseline_gap,inv.first_gap,
 b.incremental,b.surge,b.buffer,z.idle_cost,z.customer_liability,z.margin_at_risk,z.idle_cost+z.customer_liability gross,z.supplier_potential,c.scope,
 h.historical_orders,h.historical_late_pct,h.financial_as_of,r.score,r.severity,r.status,r.action,r.plan,r.spend,r.cost,r.benefit,r.option_id,r.reasons,r.confidence,
 p.purchase,p.freight,f.service_bp,f.cvar95,f.residual,f.finance,f.storage,f.writeoff,f.ecl,
 x.id chunk,x.section,x.page,x.known,x.sha256,c.authorized,c.sender,c.first_need
 FROM sessions s JOIN p5.purchase_orders o ON o.po=s.po AND o.ordered<=s.as_of JOIN p2.facilities u ON u.site=o.site AND u.supplier_id=s.sid
 JOIN p3.materials m ON m.mat=s.mat JOIN src.incidents i ON i.incident=s.incident
 JOIN p4.versions a ON a.doc=s.doc AND o.ordered BETWEEN a.valid_from AND a.valid_to AND a.known<=s.as_of
 JOIN src.inventory inv ON inv.incident=s.incident AND inv.as_of<=s.as_of JOIN balances b ON b.incident=s.incident
 JOIN src.assessments z ON z.incident=s.incident JOIN d8.decision_cases c ON c.incident=s.incident
 JOIN d8.supplier_context h ON h.incident=s.incident JOIN d8.recommendations r ON r.version=s.version
 LEFT JOIN s6.plans p ON p.id=r.plan AND p.incident=s.incident LEFT JOIN fin.scenarios f ON f.id=r.option_id AND f.incident=s.incident
 JOIN k.chunks x ON x.doc=s.doc AND x.section=z.section AND x.known<=s.as_of AND x.access='INTERNAL';
CREATE UNIQUE INDEX package_key ON packages(version);
CREATE TABLE rag(version,query,rank,chunk,doc,section,known,score,PRIMARY KEY(version,rank));
CREATE TABLE evidence AS SELECT r.id,r.version,t.tool,CASE WHEN t.tool='retrieve_clause' THEN p.doc||'/'||p.section WHEN t.tool='qualify' THEN coalesce(p.plan,p.option_id) WHEN t.tool='allocation' THEN p.plan WHEN t.tool='scenario' THEN p.option_id WHEN t.tool='agreement' THEN p.doc WHEN t.tool='sender' THEN p.contact WHEN t.tool='order' THEN p.po WHEN t.tool='material' THEN p.mat WHEN t.tool='plant' THEN p.plant WHEN t.tool='supplier' THEN p.site WHEN t.tool IN ('recommendation','risk','approval') THEN p.version ELSE p.incident END ref
 FROM tasks t JOIN requests r ON r.id=t.request JOIN packages p USING(version)
 WHERE r.role!='supplier' AND t.tool NOT IN ('authorize','package','screen','verify','draft','identify');
CREATE INDEX evidence_req ON evidence(id);
CREATE TABLE sourcing AS SELECT p.version,l.plan,l.rfq,l.sid,l.site,l.qty,l.price,l.freight,l.usable,l.expires,
 q.certificate,q.approved_until,b.revision quote_revision,b.issued,b.qty offered
 FROM packages p JOIN d8.option_allocations l ON l.plan=p.plan JOIN s6.quotes b ON b.rfq=l.rfq AND b.revision=2
 JOIN s6.qualifications q ON q.cap=l.cap AND q.plant=p.plant AND q.mat=p.mat AND q.sid=l.sid;
CREATE INDEX sourcing_version ON sourcing(version);
-- VALIDATE
SELECT version FROM sourcing JOIN packages USING(version) WHERE as_of NOT BETWEEN issued AND sourcing.expires OR as_of>approved_until OR qty>offered;
SELECT version FROM packages LEFT JOIN (SELECT version,sum(qty) allocated,sum(qty*price+freight) landed FROM sourcing GROUP BY version) USING(version) WHERE plan IS NOT NULL AND (allocated IS NULL OR allocated<incremental OR landed!=spend);
SELECT 1 WHERE (SELECT count(*) FROM packages)!=10081 OR (SELECT count(distinct version) FROM rag)!=32;
SELECT p.version FROM packages p JOIN k.contexts x USING(version) WHERE p.incremental!=x.target OR p.gross!=x.unmitigated OR p.financial_as_of>p.as_of OR p.known>p.as_of OR (p.revision=1 AND p.plan IS NOT NULL);
SELECT version FROM packages WHERE plan IS NOT NULL AND (purchase+freight!=spend OR cost!=spend+residual+finance+storage+writeoff+ecl);
SELECT p.version FROM packages p JOIN d8.option_allocations l ON l.plan=p.plan WHERE p.as_of NOT BETWEEN l.issued AND l.expires OR NOT (l.qualified AND l.capacity_ok AND l.quote_ok);
SELECT r.version FROM rag r JOIN sessions s USING(version) JOIN k.chunks x ON x.id=r.chunk WHERE r.known>s.as_of OR x.access!='INTERNAL' OR (x.kind='CONTRACT' AND x.doc!=s.doc);
SELECT e.id FROM evidence e JOIN requests r USING(id) WHERE r.role='supplier' OR e.ref IS NULL;
SELECT p.version FROM packages p JOIN k.what_if w USING(version) WHERE w.hypothetical!=CASE WHEN w.kind='EXTRA_10_UNITS' THEN p.buffer ELSE p.surge END;
