PRAGMA foreign_keys=ON;
CREATE TABLE metadata(label TEXT,history TEXT,simulation TEXT,source_sha256 TEXT,seed INTEGER);
CREATE TABLE plants(plant TEXT PRIMARY KEY,city TEXT,specialty TEXT,latitude REAL,longitude REAL,timezone TEXT);
CREATE TABLE warehouses(warehouse TEXT PRIMARY KEY,plant TEXT REFERENCES plants,kind TEXT,pallets INTEGER,max_kg INTEGER,daily_pallets INTEGER);
CREATE TABLE locations(location TEXT PRIMARY KEY,warehouse TEXT REFERENCES warehouses,zone INTEGER);
CREATE TABLE materials(mat TEXT PRIMARY KEY,name TEXT,family TEXT,unit TEXT,paise INTEGER,grams INTEGER,pack INTEGER,pallet_qty INTEGER,life_days INTEGER,inspection_days INTEGER,storage TEXT);
CREATE TABLE policies(plant TEXT REFERENCES plants,mat TEXT REFERENCES materials,location TEXT REFERENCES locations,accepted_history INTEGER,criticality TEXT,service REAL,review_days INTEGER,PRIMARY KEY(plant,mat));
CREATE TABLE products(sku TEXT PRIMARY KEY,plant TEXT REFERENCES plants,family TEXT,variant INTEGER,price INTEGER,variable_cost INTEGER,weekly_target INTEGER);
CREATE TABLE bom(parent TEXT,revision INTEGER,component TEXT,qty INTEGER,unit TEXT,loss_bp INTEGER,valid_from TEXT,valid_to TEXT,PRIMARY KEY(parent,revision,component));
CREATE TABLE lines(line TEXT PRIMARY KEY,plant TEXT REFERENCES plants,shift_count INTEGER,shift_min INTEGER,break_min INTEGER,maintenance_min INTEGER,usable_min INTEGER,idle_paise_hour INTEGER);
CREATE TABLE routing(sku TEXT REFERENCES products,step INTEGER,operation TEXT,line TEXT REFERENCES lines,setup_min INTEGER,cycle_min INTEGER,PRIMARY KEY(sku,step));
CREATE TABLE customers(customer TEXT PRIMARY KEY,segment TEXT,priority INTEGER,partial_allowed INTEGER,terms_days INTEGER);
CREATE TABLE forecast(sku TEXT REFERENCES products,created TEXT,week TEXT,forecast_qty INTEGER,firm INTEGER,remaining INTEGER,PRIMARY KEY(sku,week));
CREATE TABLE sales(so TEXT PRIMARY KEY,customer TEXT REFERENCES customers,sku TEXT REFERENCES products,placed TEXT,due TEXT,qty INTEGER,price INTEGER);
CREATE TABLE jobs(job TEXT PRIMARY KEY,so TEXT UNIQUE REFERENCES sales,line TEXT REFERENCES lines,planned TEXT,qty INTEGER,revision INTEGER);
CREATE TABLE requirements(job TEXT REFERENCES jobs,mat TEXT REFERENCES materials,need_date TEXT,net INTEGER,gross INTEGER,PRIMARY KEY(job,mat));
CREATE TABLE operations(job TEXT REFERENCES jobs,day TEXT,version INTEGER,line TEXT REFERENCES lines,start_min INTEGER,finish_min INTEGER,planned INTEGER,produced INTEGER,reason TEXT,PRIMARY KEY(job,day));
CREATE TABLE deliveries(job TEXT REFERENCES jobs,day TEXT,qty INTEGER,PRIMARY KEY(job,day));
CREATE TABLE suppliers(cap INTEGER PRIMARY KEY,sid TEXT,site TEXT,plant TEXT,mat TEXT,approved TEXT,expires TEXT,moq INTEGER,pack INTEGER,lead INTEGER,price INTEGER,freight INTEGER,kind TEXT,resource TEXT,seconds INTEGER,setup INTEGER,FOREIGN KEY(plant,mat) REFERENCES policies);
CREATE INDEX supplier_lookup ON suppliers(plant,mat);
CREATE TABLE purchases(po TEXT PRIMARY KEY,plant TEXT,mat TEXT,sid TEXT,site TEXT,ordered TEXT,due TEXT,qty INTEGER,paise INTEGER,source TEXT,FOREIGN KEY(plant,mat) REFERENCES policies);
CREATE TABLE lots(lot TEXT PRIMARY KEY,po TEXT REFERENCES purchases,batch INTEGER,arrival TEXT,release TEXT,expiry TEXT,qty INTEGER,rejected INTEGER,UNIQUE(po,batch),CHECK(rejected BETWEEN 0 AND qty));
CREATE TABLE ledger(tx INTEGER PRIMARY KEY,day TEXT,lot TEXT REFERENCES lots,mat TEXT REFERENCES materials,source TEXT,dest TEXT,kind TEXT,qty INTEGER CHECK(qty>0),unit_paise INTEGER,ref TEXT);
CREATE INDEX lot_trace ON ledger(lot,day);
CREATE TABLE reservations(job TEXT REFERENCES jobs,day TEXT,mat TEXT,requested INTEGER,reserved INTEGER,issued INTEGER,PRIMARY KEY(job,day,mat),CHECK(issued BETWEEN 0 AND reserved AND reserved<=requested));
CREATE TABLE consumption(job TEXT REFERENCES jobs,day TEXT,mat TEXT,net INTEGER,scrap INTEGER,actual INTEGER,cost INTEGER,PRIMARY KEY(job,day,mat),CHECK(net+scrap=actual));
CREATE TABLE balances(day TEXT,plant TEXT,mat TEXT,released INTEGER CHECK(released>=0),hold INTEGER CHECK(hold>=0),avg_paise INTEGER,required INTEGER,used INTEGER,open_supply INTEGER,backlog INTEGER,safety INTEGER,PRIMARY KEY(day,plant,mat),FOREIGN KEY(plant,mat) REFERENCES policies) WITHOUT ROWID;
CREATE TABLE planning(day TEXT,plant TEXT,mat TEXT,abc TEXT,xyz TEXT,mean REAL,sigma REAL,lead_mean REAL,lead_sigma REAL,samples INTEGER,method TEXT,fixed_ss INTEGER,demand_ss INTEGER,combined_ss INTEGER,empirical_ss INTEGER,safety INTEGER,rop INTEGER,eoq INTEGER,PRIMARY KEY(day,plant,mat));
CREATE TABLE shortages(id INTEGER PRIMARY KEY,day TEXT,job TEXT REFERENCES jobs,plant TEXT,mat TEXT,gap INTEGER,available INTEGER,needed INTEGER,backlog_units INTEGER,reason TEXT,UNIQUE(job,day,mat));
CREATE TABLE projections(day TEXT,plant TEXT,mat TEXT,position INTEGER,breach TEXT,stockout TEXT,peak_gap INTEGER,recovery TEXT,PRIMARY KEY(day,plant,mat));
CREATE TABLE substitutions(plant TEXT,sku TEXT,original TEXT,alternative TEXT,ratio INTEGER,status TEXT,testing_days INTEGER,PRIMARY KEY(plant,sku,original,alternative));
CREATE TABLE transfers(id TEXT PRIMARY KEY,plant TEXT,dest TEXT,mat TEXT,qty INTEGER,dispatch TEXT,arrival TEXT,km INTEGER,cost INTEGER,donor_floor INTEGER,prior_stock INTEGER,CHECK(prior_stock-qty>=donor_floor));
CREATE TABLE options(shortage INTEGER REFERENCES shortages,action TEXT,source TEXT,available INTEGER,eta TEXT,cost INTEGER,status TEXT);
CREATE TABLE replenishment(po TEXT PRIMARY KEY REFERENCES purchases,decision TEXT,position INTEGER,rop INTEGER,cap INTEGER REFERENCES suppliers,minutes INTEGER,freight INTEGER,weekly_limit INTEGER);
CREATE TABLE exposure(job TEXT PRIMARY KEY REFERENCES jobs,day TEXT,delayed INTEGER,margin_at_risk INTEGER,idle_cost INTEGER,penalty INTEGER,confirmed_recovery INTEGER,review INTEGER);
CREATE TABLE exceptions(kind TEXT,reference TEXT,qty INTEGER,detail TEXT);
CREATE VIEW daily_stock AS SELECT *,released-safety AS above_buffer,released+open_supply-backlog AS position,
 CASE WHEN backlog>0 THEN 'SHORT' WHEN released<safety THEN 'BUFFER BREACH' ELSE 'COVERED' END AS risk FROM balances;
CREATE VIEW traceability AS SELECT l.tx,l.day,l.lot,p.po,p.sid,p.site,l.mat,l.qty,l.kind,l.ref,j.so,s.sku,s.customer
 FROM ledger l JOIN lots b USING(lot) JOIN purchases p USING(po) LEFT JOIN jobs j ON j.job=l.ref LEFT JOIN sales s USING(so);
CREATE VIEW production_status AS SELECT j.job,j.line,j.planned,s.due,s.sku,s.customer,j.qty,sum(o.produced) AS completed,
 j.qty-coalesce(sum(o.produced),0) AS remaining,max(o.day) AS last_attempt FROM jobs j JOIN sales s USING(so) LEFT JOIN operations o USING(job) GROUP BY j.job;
CREATE VIEW shortage_context AS SELECT h.*,s.sku,s.customer,s.due,e.margin_at_risk,e.idle_cost,e.review
 FROM shortages h JOIN jobs j USING(job) JOIN sales s USING(so) LEFT JOIN exposure e USING(job);
CREATE VIEW metrics AS SELECT plant,mat,round(100.0*avg(backlog=0),2) AS days_without_backlog_pct,
 sum(required) AS demand,sum(used) AS consumed,sum(backlog>0) AS shortage_days,
 round(avg(released),2) AS avg_stock,round(1.0*sum(used)/nullif(avg(released),0)*365/count(*),2) AS annual_turns,
 round(avg(released)/nullif(avg(used),0),2) AS coverage_days,sum(released<safety) AS buffer_breaches
 FROM balances GROUP BY plant,mat;
CREATE VIEW customer_service AS SELECT customer,count(*) AS orders_due,
 round(100.0*avg(ontime>=qty),2) AS otif_pct,round(100.0*sum(ontime)/sum(qty),2) AS fill_pct FROM
 (SELECT customer,j.qty,coalesce(sum(CASE WHEN d.day<=s.due THEN d.qty ELSE 0 END),0) AS ontime
 FROM sales s JOIN jobs j USING(so) LEFT JOIN deliveries d USING(job) WHERE s.due<='2027-06-30' GROUP BY j.job) GROUP BY customer;
CREATE TABLE finished_movements(job TEXT REFERENCES jobs,day TEXT,sku TEXT REFERENCES products,warehouse TEXT REFERENCES warehouses,received INTEGER,dispatched INTEGER,PRIMARY KEY(job,day),CHECK(received=dispatched));

CREATE TABLE demand_profiles(sku TEXT PRIMARY KEY REFERENCES products,pattern TEXT);
CREATE VIEW demand_accuracy AS SELECT sku,pattern,count(*) weeks,sum(firm=0) zero_weeks,
 sum(firm) ordered_qty,sum(forecast_qty) forecast_qty,round(100.0*sum(abs(firm-forecast_qty))/nullif(sum(firm),0),2) wape_pct
 FROM forecast JOIN demand_profiles USING(sku) GROUP BY sku;
