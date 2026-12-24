PRAGMA foreign_keys=ON;
CREATE TABLE metadata(label,seed,cutoff);
INSERT INTO metadata VALUES('SYNTHETIC OFFLINE',6106,'2027-06-30');
CREATE TABLE requirements(incident TEXT PRIMARY KEY,po,scenario,day,plant,mat,unit,sid,site,original_qty,original_price,doc,legal_due,recovery,target,first_need,inspection,baseline_gap,disrupted_gap,unmitigated,scope);
INSERT INTO requirements SELECT i.incident,i.po,i.scenario,i.day,v.plant,v.mat,p.unit,p.sid,p.site,p.qty,p.paise,i.doc,i.legal_due,
 v.forecast_release,v.incremental_gap,v.first_gap,m.inspection_days,v.baseline_gap,v.disrupted_gap,a.gross,c.estimate_status
 FROM src.incidents i JOIN src.inventory v USING(incident) JOIN src.assessments a USING(incident) JOIN src.cost_scope c USING(incident)
 JOIN p5.purchase_orders p ON p.po=i.po JOIN p3.materials m ON v.mat=m.mat ORDER BY i.day,i.incident;
CREATE TABLE demand(incident REFERENCES requirements,day,incremental,cumulative,additional,PRIMARY KEY(incident,day));
WITH peaks AS (SELECT d.incident,d.day,incremental,max(incremental) OVER(PARTITION BY d.incident ORDER BY d.day) n
 FROM src.daily d JOIN requirements r USING(incident) WHERE target>0)
 INSERT INTO demand SELECT incident,day,incremental,n,n-lag(n,1,0) OVER(PARTITION BY incident ORDER BY day) FROM peaks;
CREATE TABLE qualifications AS SELECT c.capability cap,e.supplier_id sid,e.site,e.resource,e.kind,e.plant_id plant,e.material_id mat,
 c.approved_from,c.approved_until,e.certificate,e.valid_from,e.valid_to,e.status,c.minimum_qty moq,c.pack,c.seconds_per_unit seconds,c.changeover_min setup,
 c.expedited_pct,f.zone_id zone,s.parent_company_id parent,s.onboarding_date onboard,t.payment_days,t.discount_bp,t.advance_pct,
 t.reservation_pct,r.estimated_km km,r.transit_days transit,r.mode,m.reference_paise base,u.grams,u.life_days,u.family,
 m.required_certificate,coalesce(ps.price,m.reference_paise) reference_price
 FROM p2.capabilities c JOIN p2.eligibility e USING(capability) JOIN p2.facilities f ON e.site=f.site
 JOIN p2.suppliers s ON e.supplier_id=s.supplier_id JOIN p2.commercial_terms t ON e.supplier_id=t.supplier_id
 JOIN p2.routes r ON r.site=e.site AND e.plant_id=r.plant_id JOIN p2.materials m ON m.material_id=e.material_id
 JOIN p3.materials u ON u.mat=e.material_id LEFT JOIN p3.suppliers ps ON ps.cap=c.capability ORDER BY cap;
CREATE UNIQUE INDEX qualification_id ON qualifications(cap);
CREATE INDEX lookup ON qualifications(plant,mat);
CREATE TABLE capacity(resource,day,normal,other,buyer,reserve,maintenance,outage,free,booked DEFAULT 0,PRIMARY KEY(resource,day),
 CHECK(free=normal-other-buyer-reserve-maintenance-outage AND booked BETWEEN 0 AND free));
CREATE TABLE lots(lot TEXT PRIMARY KEY,site,mat,week,expires,finished,hold,reserved,safety,atp,booked DEFAULT 0,
 CHECK(atp=finished-hold-reserved-safety AND booked BETWEEN 0 AND atp));
CREATE TABLE candidates(incident REFERENCES requirements,cap,eligible,reason,lot REFERENCES lots,atp,ctp,free_minutes,shared_zone,shared_parent,shared_input,shock,
 samples,otif_bp,reject_bp,late_days,PRIMARY KEY(incident,cap));
CREATE TABLE rfqs(id INTEGER PRIMARY KEY,incident,cap,contact,requested,issued,deadline,status,FOREIGN KEY(incident,cap) REFERENCES candidates);
CREATE TABLE quotes(rfq REFERENCES rfqs,revision,issued,expires,qty,price,freight,market_bp,urgency_bp,discount_bp,terms,advance,dispatch,arrival,usable,available,mode,PRIMARY KEY(rfq,revision));
CREATE TABLE permissions(incident TEXT PRIMARY KEY REFERENCES requirements,doc,backup,authority,conditions,cancellation,reduction,credit_paise,customer_review);
CREATE TABLE alternatives(incident REFERENCES requirements,action,source,qty,days,cost,status,reason);
CREATE TABLE plans(id TEXT PRIMARY KEY,incident REFERENCES requirements,method,status,covered,unmet,purchase,freight,landed,solver_gap,expected_cost,p95,on_time_bp,mean_shortfall,rank,reason);
CREATE INDEX plan_case ON plans(incident);
CREATE TABLE allocations(plan REFERENCES plans,rfq REFERENCES rfqs,qty,stock,production,minutes,usable,price,freight,PRIMARY KEY(plan,rfq));
CREATE TABLE trials(plan REFERENCES plans,trial,accepted,shortfall,delay,spend,common_shock,PRIMARY KEY(plan,trial));
CREATE TABLE decisions(incident TEXT PRIMARY KEY REFERENCES requirements,plan REFERENCES plans,decision,reason,authority,day,valid_until,spend,incremental,conditional_adjustment,review_required);
CREATE TABLE reservations(plan REFERENCES plans,rfq REFERENCES rfqs,resource,day,minutes,lot REFERENCES lots,stock,PRIMARY KEY(plan,rfq,day));
CREATE TABLE executions(plan REFERENCES plans,rfq REFERENCES rfqs,replacement_po UNIQUE,ack,qty,accepted,delivery,spend,PRIMARY KEY(plan,rfq));
CREATE TABLE outcomes(incident TEXT PRIMARY KEY REFERENCES requirements,plan REFERENCES plans,accepted,unmet,spend,baseline_cost,optimized_cost,estimated_saving,status,actual_loss);
CREATE VIEW supplier_offers AS SELECT r.incident,r.id,r.contact,r.status,q.*,a.sid,a.site,a.mat,a.resource,a.moq,a.pack,a.km,a.transit,a.kind
 FROM rfqs r JOIN quotes q ON q.rfq=r.id JOIN qualifications a ON a.cap=r.cap;
CREATE VIEW summary AS SELECT r.incident,r.po,r.day,r.mat,r.unit,r.target,r.first_need,r.scope,r.unmitigated,d.plan,d.decision,d.reason,
 d.spend,d.incremental,p.unmet,p.on_time_bp,p.p95,o.accepted,o.status outcome
 FROM requirements r LEFT JOIN decisions d USING(incident) LEFT JOIN plans p ON p.id=d.plan LEFT JOIN outcomes o ON o.incident=r.incident;

CREATE TABLE schedules AS SELECT r.resource,r.site,r.daily_minutes,s.days_per_week,s.maintenance_min_week,
 coalesce(t.reservation_pct,0) reserve_pct FROM p2.resources r JOIN p2.schedules s USING(site) JOIN p2.facilities f USING(site)
 LEFT JOIN p2.commercial_terms t USING(supplier_id) WHERE EXISTS(SELECT 1 FROM qualifications q WHERE q.resource=r.resource);
CREATE UNIQUE INDEX schedule_resource ON schedules(resource);
CREATE TABLE windows(incident REFERENCES requirements,cap,day,remaining,PRIMARY KEY(incident,cap,day));
CREATE TABLE risk_inputs(incident,cap,load_bp,financial_period,financial_available,credit_pressure,history_through,PRIMARY KEY(incident,cap));
CREATE TABLE prices(rfq PRIMARY KEY REFERENCES rfqs,base,load_bp,market_bp,volume_bp,relationship_bp,emergency_bp,negotiated_bp,weight_grams,km);
CREATE TABLE verification(incident PRIMARY KEY REFERENCES requirements,reference_unmet,reference_cost,baseline_cost,solver_cost);
CREATE TABLE approval_log(incident REFERENCES requirements,step,day,action,role,status,PRIMARY KEY(incident,step));
CREATE TABLE metrics(plan PRIMARY KEY REFERENCES plans,mean_delay,mean_accepted,p95_shortfall,expected_delay_cost,mean_total,expected_service_bp);
CREATE TABLE boundaries(incident PRIMARY KEY REFERENCES requirements,benchmark_day,calendar_end,information_cutoff);
CREATE VIEW portfolio AS SELECT r.incident,r.po,r.mat,r.first_need,d.plan,d.decision,r.target,p.covered,p.unmet,p.landed,p.on_time_bp,p.p95,
 p.method,r.unmitigated,r.scope,d.conditional_adjustment,d.incremental, o.spend executed_spend,o.unmet outcome_shortfall
 FROM requirements r JOIN decisions d USING(incident) JOIN plans p ON p.id=d.plan JOIN outcomes o ON o.incident=r.incident;
CREATE VIEW selected_lines AS SELECT d.incident,d.decision,a.plan,r.cap,q.sid,q.site,a.qty,a.stock,a.production,a.minutes,a.usable,a.price,a.freight,
 a.qty*a.price+a.freight landed FROM decisions d JOIN allocations a ON a.plan=d.plan JOIN rfqs r ON r.id=a.rfq JOIN qualifications q ON q.cap=r.cap;
