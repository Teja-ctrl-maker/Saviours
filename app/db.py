import sqlite3, json
from contextlib import closing
from pathlib import Path
from fastapi import HTTPException
from app.config import DATABASE_PATH
def db():
    c=sqlite3.connect(DATABASE_PATH); c.row_factory=sqlite3.Row; return c
def init_db():
    Path(DATABASE_PATH).parent.mkdir(parents=True, exist_ok=True)
    with closing(db()) as c, c:
        c.execute("CREATE TABLE IF NOT EXISTS incidents(id TEXT PRIMARY KEY,status TEXT,request TEXT,facts TEXT,report TEXT)")
        c.execute("CREATE TABLE IF NOT EXISTS idem(key TEXT PRIMARY KEY,incident_id TEXT)")
        c.execute("CREATE TABLE IF NOT EXISTS linked_idem(key TEXT PRIMARY KEY,incident_id TEXT)")
        c.execute("""CREATE TABLE IF NOT EXISTS sample_replies(
            incident_id TEXT PRIMARY KEY, plan TEXT NOT NULL, plan_hash TEXT NOT NULL, approved_at_utc TEXT
        )""")
        c.execute("CREATE TABLE IF NOT EXISTS audit(id INTEGER PRIMARY KEY,event TEXT,details TEXT)")


def check_ready():
    path = Path(DATABASE_PATH).resolve().as_uri()
    with closing(sqlite3.connect(path + "?mode=ro", uri=True, timeout=3)) as connection:
        connection.execute("SELECT id FROM incidents LIMIT 1").fetchone()

def save(i,status,req,facts,report):
    with closing(db()) as c, c: c.execute("INSERT OR REPLACE INTO incidents VALUES(?,?,?,?,?)",(i,status,json.dumps(req),json.dumps(facts),json.dumps(report)))


def save_approval(incident_id, report):
    details = {"incident_id": incident_id, "backup_plan_id": report["approved_plan"].get("plan_id")}
    with closing(db()) as connection, connection:
        updated = connection.execute(
            "UPDATE incidents SET status=?, report=? WHERE id=? AND status='PAUSED_HITL_REQUIRED'",
            (report["status"], json.dumps(report), incident_id),
        )
        if updated.rowcount == 0:
            return False
        connection.execute("INSERT INTO audit(event,details) VALUES(?,?)",
                           ("incident_COMPLETED", json.dumps(details)))
    return True


def get(i):
    with closing(db()) as c:
        r=c.execute("SELECT * FROM incidents WHERE id=?",(i,)).fetchone()
        return dict(r) if r else None


def get_reports(incident_ids):
    placeholders = ",".join("?" for _ in incident_ids)
    with closing(db()) as connection:
        rows = connection.execute(
            f"SELECT id, report FROM incidents WHERE id IN ({placeholders})",
            incident_ids,
        ).fetchall()
    reports = {row["id"]: json.loads(row["report"]) for row in rows}
    return [reports[incident_id] for incident_id in incident_ids if incident_id in reports]

def idem_get(k):
    with closing(db()) as c:
        r=c.execute("SELECT incident_id FROM idem WHERE key=?",(k,)).fetchone()
        return r["incident_id"] if r else None
def idem_set(k,i):
    with closing(db()) as c, c: c.execute("INSERT OR IGNORE INTO idem VALUES(?,?)",(k,i))
def audit(event,details):
    with closing(db()) as c, c: c.execute("INSERT INTO audit(event,details) VALUES(?,?)",(event,json.dumps(details)))


def _linked_submission(connection, key, submitted):
    row = connection.execute("""
        SELECT request, report FROM incidents JOIN linked_idem ON incidents.id = linked_idem.incident_id
        WHERE linked_idem.key = ?
    """, (key,)).fetchone()
    if row is None:
        return None
    if json.loads(row["request"]) != submitted:
        raise HTTPException(409, "This submission key already belongs to different disruption evidence.")
    return json.loads(row["report"])


def find_linked_submission(key, submitted):
    with closing(db()) as connection:
        return _linked_submission(connection, key, submitted)


def save_linked_submission(key, submitted, report):
    with closing(db()) as connection, connection:
        connection.execute("BEGIN IMMEDIATE")
        prior = _linked_submission(connection, key, submitted)
        if prior is not None:
            return prior
        incident_id = report["incident_id"]
        connection.execute("INSERT INTO incidents VALUES (?, ?, ?, ?, ?)",
                           (incident_id, report["status"], json.dumps(submitted),
                            json.dumps({"po_linked": True}), json.dumps(report)))
        connection.execute("INSERT INTO linked_idem VALUES (?, ?)", (key, incident_id))
        connection.execute("INSERT INTO audit(event,details) VALUES (?, ?)",
                           ("linked_disruption_saved", json.dumps({"incident_id": incident_id})))
        return report


def approve_linked_disruption(incident_id, comment):
    with closing(db()) as connection, connection:
        connection.execute("BEGIN IMMEDIATE")
        row = connection.execute("SELECT report FROM incidents WHERE id = ? AND status = ?",
                                 (incident_id, "PAUSED_HITL_REQUIRED")).fetchone()
        if row is None:
            raise HTTPException(409, "Incident is not awaiting approval.")
        report = json.loads(row["report"])
        if "INCOMPLETE_FINANCIAL_EVIDENCE" in report["review"]["reasons"]:
            raise HTTPException(422, "The calculation is incomplete. Submit verified evidence before approving.")
        report["status"] = "COMPLETED"
        report["review"].update(required=False, approved=True, comment=comment)
        connection.execute("UPDATE incidents SET status = ?, report = ? WHERE id = ?",
                           (report["status"], json.dumps(report), incident_id))
        connection.execute("INSERT INTO audit(event,details) VALUES (?, ?)",
                           ("linked_disruption_approved", json.dumps({"incident_id": incident_id})))
        return report
