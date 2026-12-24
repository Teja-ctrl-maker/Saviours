CREATE TABLE entities(id TEXT PRIMARY KEY,kind,name,source,record,known);
INSERT INTO entities SELECT 'supplier:'||supplier_id,'supplier',legal_name,'p2.suppliers',supplier_id,NULL FROM p2.suppliers;
INSERT INTO entities SELECT 'group:'||group_id,'group',group_name,'p2.corporate_groups',group_id,NULL FROM p2.corporate_groups;
INSERT INTO entities SELECT 'site:'||site,'site',site,'p2.facilities',site,NULL FROM p2.facilities;
INSERT INTO entities SELECT 'zone:'||zone_id,'zone',zone_name,'p2.industrial_zones',zone_id,NULL FROM p2.industrial_zones;
INSERT INTO entities SELECT 'city:'||city_id,'city',city,'p2.cities',city_id,NULL FROM p2.cities;
INSERT INTO entities SELECT 'plant:'||plant,'plant',city,'p3.plants',plant,NULL FROM p3.plants;
INSERT INTO entities SELECT 'warehouse:'||warehouse,'warehouse',warehouse,'p3.warehouses',warehouse,NULL FROM p3.warehouses;
INSERT INTO entities SELECT 'line:'||line,'line',line,'p3.lines',line,NULL FROM p3.lines;
INSERT INTO entities SELECT 'material:'||mat,'material',name,'p3.materials',mat,NULL FROM p3.materials;
INSERT INTO entities SELECT 'job:'||job,'job',job,'p3.jobs',job,NULL FROM p3.jobs;
INSERT INTO entities SELECT 'customer:'||customer,'customer',customer,'p3.customers',customer,NULL FROM p3.customers;
INSERT INTO entities SELECT 'sale:'||so,'sale',so,'p3.sales',so,placed FROM p3.sales;
INSERT INTO entities SELECT 'contract:'||doc,'contract',doc,'p4.versions',doc,known FROM p4.versions;
INSERT INTO entities SELECT 'clause:'||doc||'/'||section,'clause',title,'p4.clauses',doc||'/'||section,NULL FROM p4.clauses;
INSERT INTO entities SELECT 'po:'||po,'po',po,'p5.purchase_orders',po,ordered FROM p5.purchase_orders;
INSERT INTO entities SELECT 'event:'||event,'event',kind,'p5.events',event,detected FROM p5.events;
INSERT INTO entities SELECT 'incident:'||incident,'incident',incident,'src.incidents',incident,day FROM src.incidents;
INSERT INTO entities SELECT 'contact:'||id,'contact',name,'p6.contacts',id,start FROM p6.contacts;
INSERT INTO entities SELECT 'message:'||mid,'message',subject,'d8.conversations',mid,day FROM d8.conversations;
INSERT INTO entities SELECT 'quote:'||rfq||'/'||revision,'quote',rfq,'s6.quotes',rfq||'/'||revision,issued FROM s6.quotes;
INSERT INTO entities SELECT 'plan:'||id,'plan',method,'s6.plans',id,NULL FROM s6.plans;
INSERT INTO entities SELECT 'scenario:'||id,'scenario',mode,'fin.scenarios',id,NULL FROM fin.scenarios;
INSERT INTO entities SELECT 'version:'||id,'version',stage,'d8.versions',id,as_of FROM d8.versions;
INSERT INTO entities SELECT 'request:'||request,'request',request,'d8.approvals',request,date(requested) FROM d8.approvals;
INSERT INTO entities SELECT 'employee:'||employee,'employee',role,'d8.employees',employee,start FROM d8.employees;
INSERT INTO entities SELECT 'policy:'||rule,'policy',description,'d8.policies',rule,NULL FROM d8.policies;
CREATE TABLE relationships(subject,relation,object,source,known,quantity);
INSERT INTO relationships SELECT 'supplier:'||supplier_id,'MEMBER','group:'||parent_company_id,'p2.suppliers',NULL,NULL FROM p2.suppliers WHERE parent_company_id IS NOT NULL;
INSERT INTO relationships SELECT 'supplier:'||supplier_id,'OPERATES','site:'||site,'p2.facilities',NULL,NULL FROM p2.facilities WHERE site IS NOT NULL;
INSERT INTO relationships SELECT 'site:'||site,'IN_ZONE','zone:'||zone_id,'p2.facilities',NULL,NULL FROM p2.facilities WHERE zone_id IS NOT NULL;
INSERT INTO relationships SELECT 'zone:'||zone_id,'LOCATED','city:'||city_id,'p2.industrial_zones',NULL,NULL FROM p2.industrial_zones WHERE city_id IS NOT NULL;
INSERT INTO relationships SELECT 'supplier:'||direct_id,'DEPENDS_ON','supplier:'||upstream_id,'p2.dependencies',NULL,share_pct FROM p2.dependencies WHERE upstream_id IS NOT NULL;
INSERT INTO relationships SELECT 'warehouse:'||warehouse,'AT','plant:'||plant,'p3.warehouses',NULL,NULL FROM p3.warehouses WHERE plant IS NOT NULL;
INSERT INTO relationships SELECT 'line:'||line,'AT','plant:'||plant,'p3.lines',NULL,NULL FROM p3.lines WHERE plant IS NOT NULL;
INSERT INTO relationships SELECT 'job:'||job,'RUNS_ON','line:'||line,'p3.jobs',NULL,NULL FROM p3.jobs WHERE line IS NOT NULL;
INSERT INTO relationships SELECT 'job:'||job,'FULFILLS','sale:'||so,'p3.jobs',NULL,NULL FROM p3.jobs WHERE so IS NOT NULL;
INSERT INTO relationships SELECT 'sale:'||so,'FOR_CUSTOMER','customer:'||customer,'p3.sales',placed,NULL FROM p3.sales WHERE customer IS NOT NULL;
INSERT INTO relationships SELECT 'material:'||mat,'REQUIRED_BY','job:'||job,'p3.requirements',NULL,gross FROM p3.requirements WHERE job IS NOT NULL;
INSERT INTO relationships SELECT 'contract:'||doc,'CONTAINS','clause:'||doc||'/'||section,'p4.clauses',NULL,NULL FROM p4.clauses WHERE doc||'/'||section IS NOT NULL;
INSERT INTO relationships SELECT 'po:'||po,'GOVERNED_BY','contract:'||doc,'p5.purchase_orders',ordered,NULL FROM p5.purchase_orders WHERE doc IS NOT NULL;
INSERT INTO relationships SELECT 'po:'||po,'FROM_SUPPLIER','supplier:'||sid,'p5.purchase_orders',ordered,NULL FROM p5.purchase_orders WHERE sid IS NOT NULL;
INSERT INTO relationships SELECT 'po:'||po,'FROM_SITE','site:'||site,'p5.purchase_orders',ordered,NULL FROM p5.purchase_orders WHERE site IS NOT NULL;
INSERT INTO relationships SELECT 'po:'||po,'DELIVER_TO','plant:'||plant,'p5.purchase_orders',ordered,NULL FROM p5.purchase_orders WHERE plant IS NOT NULL;
INSERT INTO relationships SELECT 'po:'||po,'ORDERS','material:'||mat,'p5.purchase_orders',ordered,qty FROM p5.purchase_orders WHERE mat IS NOT NULL;
INSERT INTO relationships SELECT 'event:'||event,'IMPACTS','po:'||po,'p5.links',notice_day,exposed_qty FROM p5.links WHERE po IS NOT NULL;
INSERT INTO relationships SELECT 'incident:'||incident,'CONCERNS','po:'||po,'src.incidents',day,NULL FROM src.incidents WHERE po IS NOT NULL;
INSERT INTO relationships SELECT 'message:'||mid,'REPORTS','incident:'||incident,'src.incidents',day,NULL FROM src.incidents WHERE incident IS NOT NULL;
INSERT INTO relationships SELECT 'contact:'||id,'REPRESENTS','supplier:'||sid,'p6.contacts',start,NULL FROM p6.contacts WHERE sid IS NOT NULL;
INSERT INTO relationships SELECT 'site:'||site,'CAPABILITY','material:'||mat,'s6.qualifications',approved_from,NULL FROM s6.qualifications WHERE mat IS NOT NULL;
INSERT INTO relationships SELECT 'version:'||id,'REVISION_OF','incident:'||incident,'d8.versions',as_of,NULL FROM d8.versions WHERE incident IS NOT NULL;
INSERT INTO relationships SELECT 'request:'||request,'REVIEWS','version:'||version,'d8.approvals',date(requested),NULL FROM d8.approvals WHERE version IS NOT NULL;
INSERT INTO relationships SELECT 'request:'||request,'REVIEWER','employee:'||reviewer,'d8.approval_steps',date(at),NULL FROM d8.approval_steps WHERE reviewer IS NOT NULL;
INSERT INTO relationships SELECT 'scenario:'||id,'EVALUATES','plan:'||plan,'fin.scenarios',NULL,NULL FROM fin.scenarios WHERE plan IS NOT NULL;
INSERT INTO relationships SELECT 'plan:'||plan,'ALLOCATES','supplier:'||sid,'d8.option_allocations',issued,qty FROM d8.option_allocations WHERE sid IS NOT NULL;
INSERT INTO relationships SELECT 'plan:'||plan,'USES','quote:'||rfq||'/2','d8.option_allocations',issued,qty FROM d8.option_allocations WHERE rfq||'/2' IS NOT NULL;
INSERT INTO relationships SELECT 'version:'||version,'RECOMMENDS','scenario:'||option_id,'d8.recommendations',as_of,NULL FROM d8.recommendations WHERE option_id IS NOT NULL AND revision=2;
INSERT INTO relationships SELECT 'incident:'||incident,'PROJECTED_IMPACT','job:'||job,'src.customer_impact',NULL,units FROM src.customer_impact WHERE job IS NOT NULL;
CREATE INDEX outgoing ON relationships(subject,relation);
CREATE INDEX incoming ON relationships(object,relation);
CREATE TABLE terms(alias,canonical,source,ambiguous);
INSERT INTO terms SELECT lower(legacy_name),supplier_id,'p2.suppliers',0 FROM p2.suppliers
UNION ALL SELECT lower(legal_name),supplier_id,'p2.suppliers',0 FROM p2.suppliers
UNION ALL SELECT lower(trade_name),supplier_id,'p2.suppliers',0 FROM p2.suppliers
UNION ALL SELECT lower(name),mat,'p3.materials',0 FROM p3.materials;
INSERT INTO terms VALUES ('vendor','supplier','p2.suppliers',0),('factory','site or plant','p2.facilities',1),('buffer','safety','src.inventory',0),
('available stock','released','src.inventory',0),('backup vendor','alternative','s6.plans',0),('exposure','gross or residual','fin.scenarios',1),
('sign-off','approval','d8.approvals',0),('late delivery fine','damages','p4.clauses',0),('eta','expected arrival','src.incidents',0);
CREATE INDEX by_alias ON terms(alias);
CREATE TABLE facts AS SELECT e.*,e.incident||'/1' version FROM d8.evidence e;
CREATE INDEX by_incident ON facts(incident,known);
CREATE TABLE contexts AS SELECT a.*,c.site,c.unit,c.original_qty,c.section,c.page,c.supplier_potential,c.delay_days,
 v.revision,r.split,r.first_gap,r.demand,r.safety FROM d8.application_inputs a JOIN d8.decision_cases c ON c.incident=substr(a.version,1,length(a.version)-2)
 JOIN d8.versions v ON a.version=v.id JOIN (SELECT i.*,e.split FROM src.inventory i JOIN fin.evaluation e USING(incident)) r ON r.incident=v.incident;
CREATE UNIQUE INDEX context_id ON contexts(version);
-- VALIDATE
SELECT 1 WHERE (SELECT count(*) FROM contexts)!=10081 OR (SELECT count(*) FROM facts)!=131308;
SELECT subject,relation,object FROM relationships r LEFT JOIN entities a ON a.id=r.subject LEFT JOIN entities b ON b.id=r.object WHERE a.id IS NULL OR b.id IS NULL;
SELECT ref FROM facts f JOIN contexts c USING(version) WHERE f.known>c.as_of;
SELECT 1 WHERE (SELECT count(*) FROM contexts c JOIN p2.facilities f ON c.site=f.site AND f.supplier_id=c.sid JOIN p3.materials m ON m.mat=c.mat AND m.unit=c.unit JOIN p4.versions v ON v.doc=c.doc AND v.known<=c.as_of JOIN p5.purchase_orders o ON o.po=c.po AND o.doc=c.doc AND o.mat=c.mat JOIN s6.requirements s ON s.po=c.po AND s.target=c.target JOIN fin.cases z ON z.incident=s.incident AND z.unmitigated=c.unmitigated JOIN d8.versions d ON d.id=c.version AND d.incident=z.incident)!=10081;
