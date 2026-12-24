PRAGMA foreign_keys=ON;
CREATE TABLE metadata(label,cutoff,seed,phase2_sha256,phase3_sha256,phase4_sha256);
CREATE TABLE cases(scenario TEXT PRIMARY KEY,mode,decision_day,horizon_days,description);
CREATE TABLE events(
 event TEXT PRIMARY KEY, scenario REFERENCES cases,origin,legacy_id UNIQUE,category,kind,scope,source,
 onset,detected,estimated_end,actual_end,duration_days,loss_pct,initial_severity,status,
 CHECK(duration_days>0),CHECK(loss_pct BETWEEN 0 AND 100),UNIQUE(scenario,kind,source,onset));
CREATE TABLE locations(
 event REFERENCES events,site,sid,zone,city,region,country,latitude,longitude,timezone,node,
 hazard_level,exposure_basis,PRIMARY KEY(event,site));
CREATE TABLE propagation(
 event REFERENCES events,upstream,direct,input_category,share_pct,buffer_days,switch_days,switch_paise,
 impact_start,exposed_days,capacity_loss_pct,depth,shared_group,
 PRIMARY KEY(event,direct),CHECK(exposed_days>=0));
CREATE TABLE facilities(
 event,site,resource,daily_minutes,loss_pct,exposed_days,lost_minutes,
 backup_kw,backup_hours,recovery_target_hours,modeled_recovery_hours,transfer_candidates,
 basis,PRIMARY KEY(event,site),FOREIGN KEY(event,site) REFERENCES locations);
CREATE TABLE monthly_capacity(
 resource,month,site,event,normal_min,outage_min,maintenance_min,other_commitments_min,reserve_min,free_min,used_min,
 PRIMARY KEY(resource,month), FOREIGN KEY(event,site) REFERENCES facilities,
 CHECK(normal_min=outage_min+maintenance_min+other_commitments_min+reserve_min+free_min),CHECK(free_min>=used_min));
CREATE TABLE routes(
 event,site,plant,km,mode,normal_days,extra_days,access,PRIMARY KEY(event,site,plant),
 FOREIGN KEY(event,site) REFERENCES locations);
CREATE TABLE purchase_orders(
 po TEXT PRIMARY KEY,sid,site,plant,mat,unit,source,ordered,due,qty,paise,cap,resource,doc,contract_due,contract_state,
 completed,received,rejected,accepted,outstanding,delay_paise,last_release,
 CHECK(received=accepted+rejected),CHECK(qty=received+outstanding), CHECK(min(accepted,rejected,outstanding)>=0));
CREATE TABLE batches(po REFERENCES purchase_orders,batch,dispatch,arrival,release,qty,rejected,
 PRIMARY KEY(po,batch),CHECK(dispatch<=arrival AND arrival<=release), CHECK(qty>=rejected));
CREATE TABLE promises(po REFERENCES purchase_orders,revision,recorded,promised,quantity,PRIMARY KEY(po,revision));
CREATE TABLE changes(po TEXT PRIMARY KEY REFERENCES purchase_orders,kind,new_due,known,effective,status);
CREATE TABLE links(
 event,po REFERENCES purchase_orders,site,plant,basis,notice_day,overlap_days,exposed_qty,
 PRIMARY KEY(event,po),FOREIGN KEY(event,site,plant) REFERENCES routes);
CREATE TABLE stress_capacity(
 scenario REFERENCES cases,resource,day,event REFERENCES events,normal_min,loss_min,available_min,
 PRIMARY KEY(scenario,resource,day),CHECK(normal_min=available_min+loss_min AND available_min>=0));
CREATE TABLE impacts(
 scenario REFERENCES cases,po REFERENCES purchase_orders,as_of,legal_due,previous_promise,latest_promise,
 baseline_eta,projected_eta,projected_release,forecast_delay_days,affected,unaffected,at_risk_paise,
 evidence,PRIMARY KEY(scenario,po),CHECK(min(affected,unaffected)>=0));
CREATE INDEX link_po ON links(po);
CREATE INDEX facility_site ON facilities(site);
CREATE VIEW order_report AS SELECT i.*,p.sid,p.site,p.plant,p.mat,p.unit,p.ordered,p.due,p.qty,p.doc,
 p.contract_due,p.completed,p.last_release,p.received,p.rejected,p.accepted,p.outstanding,p.delay_paise,
 max(0,cast(julianday(p.completed)-julianday(p.contract_due) AS integer)) actual_delay_days
 FROM impacts i JOIN purchase_orders p USING(po);
CREATE VIEW facility_report AS SELECT f.*,l.sid,l.city,l.zone,l.node,
 daily_minutes*exposed_days-lost_minutes modeled_remaining_minutes FROM facilities f JOIN locations l USING(event,site);
CREATE VIEW shared_risk AS SELECT event,upstream,count(*) supplier_count,sum(exposed_days>0) exposed_suppliers FROM propagation GROUP BY event,upstream;
CREATE VIEW event_summary AS SELECT e.*,coalesce(a.sites,0) sites,coalesce(a.suppliers,0) suppliers,coalesce(b.pos,0) pos
 FROM events e LEFT JOIN (SELECT event,count(*) sites,count(distinct sid) suppliers FROM locations GROUP BY event) a USING(event)
 LEFT JOIN (SELECT event,count(*) pos FROM links GROUP BY event) b USING(event);
CREATE VIEW order_evidence AS SELECT i.scenario,i.po,i.as_of,
 case when i.scenario='REPLAY' then sum(case when dispatch<=as_of then b.qty else 0 end) end dispatched,
 case when i.scenario='REPLAY' then sum(case when dispatch<=as_of and arrival>as_of then b.qty else 0 end) end in_transit,
 sum(case when arrival<=as_of then b.qty else 0 end) received,
 sum(case when release<=as_of then b.qty-b.rejected else 0 end) usable,
 sum(case when release<=as_of then b.rejected else 0 end) rejected
 FROM impacts i LEFT JOIN batches b USING(po) GROUP BY i.scenario,i.po;

CREATE TABLE continuity AS SELECT site,plan,target_hours,modeled_recovery_hours,peak_kw,critical_kw,backup_kw,fuel_l,
 consumption_lph,water_l_day,water_reserve_l,employees FROM p2.facilities JOIN p2.continuity USING(site) JOIN p2.utilities USING(site);
CREATE UNIQUE INDEX continuity_site ON continuity(site);
CREATE TABLE transfer_options AS SELECT capability cap,site origin,destination,tooling_hours,approval_date,expires,cost_paise
 FROM p2.transfer_qualifications JOIN p2.capabilities USING(capability) JOIN p2.resources USING(resource) WHERE compatible=1;
CREATE INDEX transfer_cap ON transfer_options(cap);
CREATE VIEW transfer_review AS SELECT i.po,i.scenario,t.origin,t.destination,t.tooling_hours,t.cost_paise,
 CASE WHEN t.approval_date IS NULL OR t.expires IS NULL THEN 'MISSING_APPROVAL'
 WHEN i.as_of NOT BETWEEN t.approval_date AND t.expires THEN 'OUTSIDE_VALIDITY'
 WHEN EXISTS(SELECT 1 FROM facilities f JOIN events e USING(event) WHERE f.site=t.destination AND e.scenario=i.scenario
 AND coalesce(e.actual_end,e.estimated_end)>i.as_of AND e.onset<=i.as_of AND f.lost_minutes>0) THEN 'SHARED_EXPOSURE'
 ELSE 'REVIEW_CAPACITY' END AS status FROM impacts i JOIN purchase_orders p USING(po) JOIN transfer_options t USING(cap) WHERE affected>0;
CREATE VIEW timeline AS SELECT e.event,e.scenario,e.kind,e.scope,e.source,e.onset,e.detected,e.estimated_end,e.actual_end,
 e.status,e.initial_severity,min(l.notice_day) first_order_notice,max(l.notice_day) last_order_notice
 FROM events e LEFT JOIN links l USING(event) GROUP BY e.event;
CREATE VIEW projected_recovery AS SELECT f.event,f.site,case when f.exposed_days>0 then coalesce(g.impact_start,e.onset) end impact_start,e.estimated_end,
 f.recovery_target_hours,f.modeled_recovery_hours,
 CASE WHEN f.lost_minutes>0 THEN datetime(e.estimated_end,'+'||f.modeled_recovery_hours||' hours') END projected_full_recovery,
 CASE WHEN f.lost_minutes>0 THEN f.modeled_recovery_hours>f.recovery_target_hours END target_at_risk
 FROM facilities f JOIN events e USING(event) JOIN locations l USING(event,site)
 LEFT JOIN propagation g ON g.event=e.event AND g.direct=l.sid WHERE e.origin='STRESS';
CREATE VIEW performance AS SELECT p.po,p.qty,p.received,p.accepted,p.rejected,p.outstanding,p.qty-p.accepted accepted_gap,
 p.contract_due,p.completed,p.last_release,p.contract_state,p.delay_paise, i.projected_eta,
 CASE WHEN i.scenario='REPLAY' THEN cast(julianday(p.completed)-julianday(i.projected_eta) as integer) END eta_error_days
 FROM purchase_orders p JOIN impacts i USING(po);
CREATE VIEW link_review AS SELECT l.*,e.scenario,e.kind,e.source,e.onset,e.actual_end,e.estimated_end,
 CASE WHEN l.basis='MONTHLY_ONLY' THEN 'NO_OVERLAP' WHEN l.basis='REPORTED_ONLY' THEN 'UNVERIFIED'
 WHEN l.basis='STRESS_EXPOSURE' THEN 'SIMULATED' ELSE 'OVERLAP_ONLY' END timing_evidence
 FROM links l JOIN events e USING(event);

CREATE VIEW release_status AS SELECT p.po,
 sum(CASE WHEN arrival<='2027-06-30' AND release>'2027-06-30' THEN b.qty ELSE 0 END) quality_hold,
 sum(CASE WHEN release<='2027-06-30' THEN b.qty-b.rejected ELSE 0 END) released_good,
 sum(CASE WHEN release<='2027-06-30' THEN b.rejected ELSE 0 END) released_rejects,
 p.outstanding FROM purchase_orders p LEFT JOIN batches b USING(po) GROUP BY p.po;
CREATE VIEW order_status AS SELECT p.po,p.doc,p.contract_due,p.completed,p.last_release,p.qty,p.unit,r.quality_hold,r.released_good,r.released_rejects,r.outstanding,
 CASE WHEN p.outstanding=p.qty THEN 'AWAITING_RECEIPT' WHEN p.outstanding>0 THEN 'PARTIAL_RECEIPT'
 WHEN quality_hold>0 THEN 'AWAITING_RELEASE' WHEN released_rejects>0 THEN 'RECEIVED_WITH_REJECTS'
 ELSE 'RECEIVED' END status FROM purchase_orders p JOIN release_status r USING(po);
