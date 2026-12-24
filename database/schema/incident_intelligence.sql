CREATE TABLE metadata(label,cutoff,version);
INSERT INTO metadata VALUES('SYNTHETIC OFFLINE','2027-06-30','5G-P');
CREATE TABLE threads(thread TEXT PRIMARY KEY,po UNIQUE,sid);
CREATE TABLE messages(mid INTEGER PRIMARY KEY,thread REFERENCES threads,parent REFERENCES messages,seq,day,sender,recipient,contact,direction,kind,subject,body,hash,source_id UNIQUE,authority,certainty,needs_reply,UNIQUE(thread,seq));
CREATE INDEX msg_kind ON messages(kind);
CREATE TABLE documents(did TEXT PRIMARY KEY,mid REFERENCES messages,kind,issuer,issued,received,po,filename,sha256,content,verification);
CREATE INDEX doc_message ON documents(mid);
CREATE TABLE facts(fid INTEGER PRIMARY KEY,mid REFERENCES messages,did REFERENCES documents,field,value,assertion,known,quote,start_pos,end_pos);
CREATE INDEX fact_message ON facts(mid);
CREATE TABLE conflicts(po TEXT PRIMARY KEY,prior_fact REFERENCES facts,current_fact REFERENCES facts,resolution,reason);
CREATE TABLE incidents(incident TEXT PRIMARY KEY,po UNIQUE,scenario,mid REFERENCES messages,day,owner,decision_due,priority,state,doc,legal_due,eta,confidence);
CREATE TABLE incident_events(incident REFERENCES incidents,event,PRIMARY KEY(incident,event));
CREATE TABLE history(incident REFERENCES incidents,seq,day,state,evidence,PRIMARY KEY(incident,seq));
CREATE TABLE inventory(incident TEXT PRIMARY KEY REFERENCES incidents,plant,mat,as_of,released,hold,backlog,safety,demand,other_supply,baseline_gap,disrupted_gap,incremental_gap,first_gap,buffer_breach,baseline_release,forecast_release,horizon);
CREATE TABLE daily(incident REFERENCES incidents,day,demand,inbound,baseline,disrupted,incremental,PRIMARY KEY(incident,day));
CREATE TABLE customer_impact(incident REFERENCES incidents,job,so,customer,sku,line,need_date,material_gap,units,due,forecast_completion,customer_doc,margin_at_risk,penalty,idle_minutes,idle_paise,PRIMARY KEY(incident,job));
CREATE TABLE assessments(incident TEXT PRIMARY KEY REFERENCES incidents,doc,section,page,charge_days,supplier_potential,relief,customer_liability,idle_cost,gross,realized_recovery,net,margin_at_risk,confidence_reason);
CREATE TABLE options(id INTEGER PRIMARY KEY,incident REFERENCES incidents,action,supplier,site,qty,available_day,purchase,freight,premium,residual,total,status,reason,cap,chosen,approval);
CREATE INDEX option_incident ON options(incident);
CREATE TABLE decisions(incident TEXT PRIMARY KEY REFERENCES incidents,recommended REFERENCES options,selected REFERENCES options,review,reason,role,requested,deadline,status,decided,override_reason);
CREATE TABLE drafts(incident TEXT PRIMARY KEY REFERENCES incidents,mid REFERENCES messages,recipient,subject,body,intent,clause,approval_required,status,version);
CREATE TABLE outcomes(incident TEXT PRIMARY KEY REFERENCES incidents,source,actual_arrival,accepted,rejected,actual_delay,assessed,claim_state,recovered,resolution,actual_loss,avoided_loss);
CREATE TABLE evaluation(case_id TEXT PRIMARY KEY,incident REFERENCES incidents,mid REFERENCES messages,split,expected_supplier,po,material,event_types,quantity,eta,days,doc,clause,penalty,option_id,review,required_facts,forbidden,answerability,difficulty);
CREATE VIEW case_report AS SELECT i.incident,i.po,i.day,i.scenario,i.state,i.legal_due,i.eta,i.confidence,
 v.incremental_gap,a.gross,a.supplier_potential,d.review,d.status,o.action,o.supplier,o.total,r.intent
 FROM incidents i JOIN inventory v USING(incident) JOIN assessments a USING(incident) JOIN decisions d USING(incident)
 JOIN options o ON o.id=d.recommended JOIN drafts r ON r.incident=i.incident;
CREATE VIEW inbox AS SELECT mid,thread,parent,day,sender,recipient,subject,body FROM messages WHERE direction='IN';
CREATE VIEW resolution_events AS SELECT incident,day,state,evidence FROM history WHERE seq>=4;

CREATE TABLE reviews(incident REFERENCES incidents,kind,requested,decided,decision,approver,section,source,PRIMARY KEY(incident,kind));
CREATE TABLE evidence_links(incident REFERENCES incidents,mid REFERENCES messages,relationship,known,PRIMARY KEY(incident,mid));
CREATE TABLE followups(incident REFERENCES incidents,stage,day,recipient,subject,body,status,PRIMARY KEY(incident,stage));
CREATE TABLE mitigation_screen(incident REFERENCES incidents,action,source,qty,days,approval,reason);
CREATE TABLE delivery_outcomes(incident REFERENCES incidents,job,so,actual_dispatch,customer_penalty,contract_state,PRIMARY KEY(incident,job));
CREATE VIEW source_evidence AS SELECT incident,evidence_links.mid,relationship,known FROM evidence_links JOIN incidents USING(incident) WHERE known<=day;
CREATE VIEW history_only AS SELECT incident,po,day,doc,legal_due,eta FROM incidents WHERE scenario='REPLAY';
CREATE TABLE cost_scope(incident TEXT PRIMARY KEY REFERENCES incidents,unallocated_qty,truncated,estimate_status,unpriced_loss);
CREATE VIEW routing AS SELECT i.incident,i.po,i.day,d.role,d.reason,d.review,a.gross AS modeled_gross_paise,c.unallocated_qty,c.truncated,c.estimate_status,
 o.supplier,o.action,o.purchase,o.freight,o.premium,o.total AS incremental_option_paise,o.status AS feasibility,o.reason AS conditions
 FROM incidents i JOIN decisions d USING(incident) JOIN assessments a USING(incident) JOIN cost_scope c USING(incident) JOIN options o ON d.recommended=o.id;
CREATE VIEW review_history AS SELECT r.incident,r.kind,r.requested,r.decided,r.decision,r.section,r.source,d.role,r.approver
 FROM reviews r JOIN decisions d USING(incident);
CREATE VIEW claim_history AS SELECT * FROM claim_events;
CREATE TABLE claim_events(incident REFERENCES incidents,claim,seq,day,status,paise,PRIMARY KEY(claim,seq));
