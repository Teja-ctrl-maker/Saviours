import sqlite3, json
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from fastapi import HTTPException
from backend import PROJECT_ROOT
from backend.app.config import DATABASE_PATH

SCHEMA = PROJECT_ROOT / "database" / "schema" / "dashboard.sql"

def db():
    c=sqlite3.connect(DATABASE_PATH); c.row_factory=sqlite3.Row; return c
def init_db():
    Path(DATABASE_PATH).parent.mkdir(parents=True, exist_ok=True)
    with closing(db()) as c, c:
        c.executescript(SCHEMA.read_text(encoding="utf-8"))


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

def audit(event,details):
    with closing(db()) as c, c: c.execute("INSERT INTO audit(event,details) VALUES(?,?)",(event,json.dumps(details)))


def _submission(connection, key, submitted, linked):
    table = "linked_idem" if linked else "idem"
    row = connection.execute(f"""
        SELECT request, report FROM incidents JOIN {table} ON incidents.id = {table}.incident_id
        WHERE {table}.key = ?
    """, (key,)).fetchone()
    if row is None:
        return None
    if json.loads(row["request"]) != submitted:
        raise HTTPException(409, "This submission key already belongs to different disruption evidence.")
    return json.loads(row["report"])


def workspace_overview():
    today = datetime.now(timezone(timedelta(hours=5, minutes=30))).date()
    daily = {(today - timedelta(days=offset)).isoformat(): 0 for offset in range(6, -1, -1)}
    counts = {"total": 0, "pending": 0, "completed": 0, "unknown_exposure": 0}
    exposure = Decimal("0.00")
    has_lower_bound = False
    recent = []
    undated = 0
    uri = Path(DATABASE_PATH).resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True, timeout=3)) as connection:
        connection.row_factory = sqlite3.Row
        for row in connection.execute("SELECT id, status, request, report FROM incidents ORDER BY rowid DESC"):
            report = json.loads(row["report"])
            request = json.loads(row["request"])
            financials = report.get("financial_breakdown") or {}
            assessed_on = request.get("as_of_ist") or request.get("source_date")
            try:
                assessed_on = date.fromisoformat(assessed_on).isoformat()
            except (TypeError, ValueError):
                assessed_on = None
                undated += 1
            if assessed_on in daily:
                daily[assessed_on] += 1
            counts["total"] += 1
            counts["pending"] += row["status"] == "PAUSED_HITL_REQUIRED"
            counts["completed"] += row["status"] == "COMPLETED"
            amount = financials.get("total_exposure")
            if amount is None:
                counts["unknown_exposure"] += 1
            else:
                exposure += Decimal(amount)
                has_lower_bound |= bool(financials.get("exposure_is_lower_bound"))
            if len(recent) < 5:
                recent.append({"incident_id": row["id"][:8], "status": row["status"], "assessment_day": assessed_on,
                               "report": {"affected_pos": report.get("affected_pos", []),
                                          "financial_breakdown": {"total_exposure": amount,
                                                                  "exposure_is_lower_bound": bool(financials.get("exposure_is_lower_bound"))}}})
    return {**counts, "exposure": str(exposure), "has_lower_bound": has_lower_bound,
            "recent": recent, "daily": daily, "undated": undated}


def find_submission(key, submitted, *, linked=False):
    with closing(db()) as connection:
        return _submission(connection, key, submitted, linked)


def save_submission(key, submitted, facts, report, *, linked=False):
    table = "linked_idem" if linked else "idem"
    with closing(db()) as connection, connection:
        connection.execute("BEGIN IMMEDIATE")
        prior = _submission(connection, key, submitted, linked)
        if prior is not None:
            return prior
        incident_id = report["incident_id"]
        connection.execute("INSERT INTO incidents VALUES (?, ?, ?, ?, ?)",
                           (incident_id, report["status"], json.dumps(submitted),
                            json.dumps(facts), json.dumps(report)))
        connection.execute(f"INSERT INTO {table} VALUES (?, ?)", (key, incident_id))
        connection.execute("INSERT INTO audit(event,details) VALUES (?, ?)",
                           ("linked_disruption_saved" if linked else "incident_" + report["status"],
                            json.dumps({"incident_id": incident_id})))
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
        if report.get("dataset") == "SYNTHETIC":
            from backend.app.mitigation import finalize
            finalize(report)
        connection.execute("UPDATE incidents SET status = ?, report = ? WHERE id = ?",
                           (report["status"], json.dumps(report), incident_id))
        connection.execute("INSERT INTO audit(event,details) VALUES (?, ?)",
                           ("linked_disruption_approved", json.dumps({"incident_id": incident_id})))
        return report
