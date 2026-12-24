CREATE TABLE departments(name TEXT PRIMARY KEY);
INSERT INTO departments VALUES ('Procurement'),('Supply chain'),('Production'),('Inventory'),('Logistics'),('Quality'),('Engineering'),('Finance'),('Legal'),('Risk'),('Customer service'),('Management');
CREATE TABLE employees(employee TEXT PRIMARY KEY,plant,department REFERENCES departments,role,manager REFERENCES employees DEFERRABLE INITIALLY DEFERRED,email,start,expiry,calendar);
CREATE TABLE calendars(id TEXT PRIMARY KEY,zone,opens,closes,days);
INSERT INTO calendars VALUES ('DUTY','Asia/Kolkata','09:00','18:00','Daily synthetic on-call rotation');
CREATE TABLE authority(employee REFERENCES employees,action REFERENCES actions,ceiling,valid_from,valid_to,PRIMARY KEY(employee,action));
CREATE TABLE delegations(employee REFERENCES employees,delegate REFERENCES employees,start,expiry,PRIMARY KEY(employee,start));
CREATE TABLE approvals(request TEXT PRIMARY KEY,version REFERENCES recommendations(version),original REFERENCES options(option_id),selected REFERENCES options(option_id),amount,basis,requested,due,decided,status,snapshot,override_reason,expires);
CREATE TABLE approval_steps(request REFERENCES approvals DEFERRABLE INITIALLY DEFERRED,seq,department,assigned REFERENCES employees,reviewer REFERENCES employees,decision,at,PRIMARY KEY(request,seq));
CREATE TABLE escalations(request REFERENCES approvals DEFERRABLE INITIALLY DEFERRED,assigned REFERENCES employees,target REFERENCES employees,reminder,escalated,reason);
CREATE VIEW approved_options AS SELECT a.*,o.plan,o.action,o.cost,o.shortage,o.service_bp,o.benefit FROM approvals a JOIN options o ON o.option_id=a.selected WHERE a.status='APPROVED';
CREATE INDEX step_owner ON approval_steps(request,department);
-- VALIDATE
PRAGMA main.foreign_key_check;
SELECT s.request FROM approval_steps s WHERE s.reviewer!=s.assigned AND NOT EXISTS(SELECT 1 FROM delegations d WHERE d.employee=s.assigned AND d.delegate=s.reviewer AND date(s.at) BETWEEN d.start AND d.expiry);
SELECT a.request FROM approved_options a JOIN comparisons c ON c.option_id=a.selected WHERE
 (c.reasons LIKE '%AMENDMENT%' AND NOT EXISTS(SELECT 1 FROM approval_steps s WHERE s.request=a.request AND s.department='Legal'))
 OR (c.reasons LIKE '%URGENT%' AND NOT EXISTS(SELECT 1 FROM approval_steps s WHERE s.request=a.request AND s.department='Production'));
SELECT 1 WHERE (SELECT count(*) FROM approvals)!=(SELECT count(*) FROM recommendations WHERE status!='SCREENED');
SELECT a.request FROM approvals a JOIN recommendations r ON a.version=r.version JOIN comparisons c ON c.option_id=a.selected
WHERE c.version!=r.version OR a.original!=r.option_id OR a.amount!=c.spend OR a.basis!=max(c.spend,r.unmitigated)
 OR (a.original!=a.selected AND a.override_reason IS NULL) OR (a.status='APPROVED' AND (r.status!='REVIEW' OR c.status!='REVIEW' OR a.decided IS NULL OR a.decided>a.due OR a.decided>a.expires OR a.decided<a.requested));
SELECT a.request FROM approved_options a WHERE NOT EXISTS(SELECT 1 FROM approval_steps s WHERE s.request=a.request AND s.department='Procurement')
 OR (a.amount>0 AND NOT EXISTS(SELECT 1 FROM approval_steps s WHERE s.request=a.request AND s.department='Finance'));
SELECT s.request FROM approval_steps s JOIN approvals a USING(request) JOIN options o ON o.option_id=a.selected JOIN recommendations r ON r.version=a.version
 JOIN employees e ON s.reviewer=e.employee LEFT JOIN authority h ON h.employee=e.employee AND h.action=o.action
 WHERE s.decision='APPROVED' AND (h.ceiling IS NULL OR h.ceiling<a.basis OR e.plant!=r.plant OR s.department!=e.department
 OR date(s.at) NOT BETWEEN h.valid_from AND h.valid_to OR date(s.at) NOT BETWEEN e.start AND e.expiry OR s.at>a.due OR s.at<a.requested);
SELECT request FROM approval_steps JOIN approvals USING(request) WHERE status='APPROVED' AND decision!='APPROVED';
SELECT request FROM escalations JOIN approvals USING(request) WHERE escalated<due OR reminder>escalated OR status!='ESCALATED';
SELECT version FROM recommendations WHERE status='SCREENED' AND (unmitigated>85000000 OR confidence<0.85 OR spend>0);
SELECT 1 WHERE NOT EXISTS(SELECT 1 FROM approved_options WHERE amount>0);
