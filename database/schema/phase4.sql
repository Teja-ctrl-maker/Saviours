PRAGMA foreign_keys=ON;
CREATE TABLE metadata(label,cutoff,phase2_sha256,phase3_sha256,register_sha256,prices_sha256);
CREATE TABLE templates(family TEXT PRIMARY KEY,side,method,profile);
CREATE TABLE agreements(id TEXT PRIMARY KEY,party UNIQUE,name,side,family REFERENCES templates,owner,buyer,start,payment_days,discount_bp,reservation_pct,advance_pct,partial_allowed,priority,guarantor);
CREATE TABLE versions(doc TEXT PRIMARY KEY,id REFERENCES agreements,revision,valid_from,valid_to,known,method,grace,rate,cap_bp,annual_cap,otif_bp,notice_days,partial_min_pct,UNIQUE(id,revision));
CREATE TABLE clauses(doc REFERENCES versions,section,parent,page,title,body,cross_ref,visible_from,PRIMARY KEY(doc,section));
CREATE TABLE documents(doc TEXT PRIMARY KEY REFERENCES versions,path,sha256,pages);
CREATE TABLE procurement AS SELECT c.capability cap,f.supplier_id party,f.site,c.plant_id plant,c.material_id mat,c.minimum_qty moq,c.pack,c.approved_from,c.approved_until,c.expedited_pct,m.required_certificate,k.target_hours
 FROM p2.capabilities c JOIN p2.resources r USING(resource) JOIN p2.facilities f USING(site) JOIN p2.materials m USING(material_id) JOIN p2.continuity k USING(site);
CREATE UNIQUE INDEX procurement_id ON procurement(cap);
CREATE TABLE tiers AS SELECT * FROM p2.price_tiers;
CREATE TABLE sales_scope AS SELECT DISTINCT customer party,s.sku,p.plant,j.revision FROM p3.sales s JOIN p3.jobs j USING(so) JOIN p3.products p USING(sku);
CREATE TABLE orders(ref TEXT PRIMARY KEY,doc REFERENCES versions,plant,item,site,cap REFERENCES procurement(cap),job,revision,placed,due,qty,price,source);
CREATE TABLE amendments(ref TEXT PRIMARY KEY REFERENCES orders,kind,section,old_value,new_value,requested,effective,known,status,approver,reason);
CREATE TABLE relief(ref TEXT PRIMARY KEY REFERENCES orders,event_id,site,cause,onset,issuer,notice,attributable,mitigation,decision,admitted,decided);
CREATE TABLE obligations(ref REFERENCES orders,kind,section,actor,deadline,observed,state,evidence,PRIMARY KEY(ref,kind));
CREATE TABLE results(ref TEXT PRIMARY KEY REFERENCES orders,deadline,completed,remaining,rejected,late,excused,charge_days,assessment,raw_paise,line_limit,assessed,state);
CREATE TABLE sla(doc REFERENCES versions,month,samples,excluded,on_time,accepted,total,otif_bp,quality_bp,state,credit,PRIMARY KEY(doc,month));
CREATE TABLE claims(claim TEXT PRIMARY KEY,doc REFERENCES versions,ref REFERENCES orders,month,kind,section,opened,amount);
CREATE TABLE events(claim REFERENCES claims,seq,day,status,amount,evidence,PRIMARY KEY(claim,seq));
CREATE TRIGGER immutable_update BEFORE UPDATE ON events BEGIN SELECT raise(ABORT,'append only'); END;
CREATE TRIGGER immutable_delete BEFORE DELETE ON events BEGIN SELECT raise(ABORT,'append only'); END;
CREATE TABLE permissions(doc REFERENCES versions,action,decision,authority,conditions,PRIMARY KEY(doc,action));
CREATE TABLE ledger(entry TEXT PRIMARY KEY,day,plant,category,amount,ref);
CREATE TABLE benchmark(po TEXT PRIMARY KEY,contract,revision,deadline,revised,days,gap,forecast_paise,state);
CREATE VIEW exposure AS SELECT day,plant,sum(CASE WHEN category!='RECOVERED' THEN amount ELSE 0 END) gross,
 sum(CASE WHEN category='RECOVERED' THEN amount ELSE 0 END) recovered,
 sum(CASE WHEN category='RECOVERED' THEN -amount ELSE amount END) net,
 sum(CASE WHEN category!='RECOVERED' THEN amount ELSE 0 END)>85000000 review_gross
 FROM ledger GROUP BY day,plant;
CREATE VIEW claim_status AS SELECT c.*,e.status,e.day,e.amount current_amount FROM claims c JOIN events e USING(claim)
 WHERE seq=(SELECT max(seq) FROM events WHERE claim=c.claim);
CREATE VIEW citations AS SELECT o.ref,o.placed,v.id,v.valid_from,v.valid_to,v.known,c.*,d.path FROM orders o JOIN versions v USING(doc) JOIN clauses c USING(doc) JOIN documents d USING(doc) WHERE c.parent!='A' OR c.title=o.ref;
CREATE VIEW annual_usage AS SELECT v.id,substr(assessment,1,4) year,sum(assessed) used,max(annual_cap) ceiling FROM results JOIN orders USING(ref) JOIN versions v USING(doc) GROUP BY 1,2;
CREATE VIEW exceptions AS SELECT ref,state AS reason FROM results WHERE assessed IS NULL UNION ALL SELECT ref,kind FROM obligations WHERE state IN ('BREACH','REVIEW');
