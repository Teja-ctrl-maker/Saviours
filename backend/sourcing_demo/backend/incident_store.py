"""SQLite persistence for SupplyGuard ingestion, report checkpoints and approvals."""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from hashlib import sha256
import json
from pathlib import Path
import re
import sqlite3
from uuid import uuid4

from backend import PROJECT_ROOT

SCHEMA = PROJECT_ROOT / "database" / "schema" / "what_if.sql"
DEFAULT_DB = PROJECT_ROOT / "sourcing_demo/outputs/supplyguard_workflow_database/supplyguard_incidents.sqlite"
APPLICATION_ID = 1397180740
SCHEMA_VERSION = 1
EXPOSURE_THRESHOLD_PAISE = 85_000_000
MIN_CONFIDENCE = Decimal("0.85")
MAX_SQLITE_INR = Decimal("92233720368547758.07")


class IdempotencyConflict(ValueError):
    """The same key was already bound to different request content."""


class StaleClaim(ValueError):
    """The caller no longer owns the processing lease."""


class RevisionConflict(ValueError):
    """The action refers to a report revision that is no longer current."""


class InvalidIncidentState(ValueError):
    """The incident's current state does not allow this action."""


@dataclass(frozen=True)
class IngestClaim:
    incident_id: str
    status: str
    lease_token: str | None


@dataclass(frozen=True)
class ReportDecision:
    status: str
    exposure_paise: int
    confidence_score: str
    reasons: tuple[str, ...]
    report_json: str


def fingerprint(payload: bytes) -> str:
    """Hash the validated request and attachment bytes supplied by the caller."""
    return sha256(payload).hexdigest()


def initialize(path: Path) -> None:
    """Create this schema once and reject a different database or schema version."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path, timeout=5, isolation_level=None)) as connection:
        application_id = connection.execute("PRAGMA application_id").fetchone()[0]
        version = connection.execute("PRAGMA user_version").fetchone()[0]
        if (application_id, version) == (APPLICATION_ID, SCHEMA_VERSION):
            return
        occupied = connection.execute("SELECT 1 FROM sqlite_master WHERE name NOT LIKE 'sqlite_%' LIMIT 1").fetchone()
        if application_id or version or occupied:
            raise ValueError("The file is not an empty or supported SupplyGuard workflow database.")
        if connection.execute("PRAGMA journal_mode = WAL").fetchone()[0].lower() != "wal":
            raise ValueError("Could not initialize the workflow database in WAL mode.")
        connection.execute("PRAGMA foreign_keys = ON")
        connection.executescript(SCHEMA.read_text(encoding="utf-8-sig"))


def prepare_report(report: Mapping) -> ReportDecision:
    """Derive the gate from a validated report payload and preserve its source evidence."""
    if {"incident_id", "status", "revision", "approval"}.intersection(report):
        raise ValueError("The database owns the incident status, approval and revision fields.")
    breakdown = report.get("financial_breakdown")
    if not isinstance(breakdown, Mapping) or breakdown.get("currency") != "INR":
        raise ValueError("Report financial_breakdown.currency must be INR.")
    try:
        exposure = Decimal(str(breakdown.get("total_exposure")))
        confidence = Decimal(str(report.get("confidence_score")))
    except InvalidOperation as error:
        raise ValueError("Exposure and confidence must be decimal values.") from error
    if not exposure.is_finite() or exposure < 0 or not confidence.is_finite() or not 0 <= confidence <= 1:
        raise ValueError("Exposure must be nonnegative and confidence must be between 0 and 1.")
    if exposure > MAX_SQLITE_INR or exposure != exposure.quantize(Decimal("0.01")):
        raise ValueError("Exposure must be representable as a whole number of paise.")
    paise = int(exposure * 100)
    reasons = tuple(
        reason for reason, condition in (
            ("exposure_above_threshold", paise > EXPOSURE_THRESHOLD_PAISE),
            ("confidence_below_threshold", confidence < MIN_CONFIDENCE),
        ) if condition
    )
    status = "PAUSED_HITL_REQUIRED" if reasons else "COMPLETED"
    serialized = json.dumps(dict(report), ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":"))
    return ReportDecision(status, int(paise), str(confidence), reasons, serialized)


def find_incident(connection, incident_id):
    row = connection.execute("SELECT * FROM incidents WHERE incident_id = ?", (incident_id,)).fetchone()
    if row is None:
        raise LookupError(f"Unknown incident {incident_id}.")
    return row


def record_event(connection, incident_id, event, time_utc, revision=None):
    connection.execute(
        """INSERT INTO incident_events (incident_id, event_type, event_at_utc, report_revision)
           VALUES (?, ?, ?, ?)""", (incident_id, event, time_utc, revision)
    )


def require_processing_claim(row, lease_token):
    if row["status"] != "PROCESSING" or row["lease_token"] != lease_token:
        raise StaleClaim("The processing lease has been replaced or the incident is already finalized.")


def require_revision(row, expected_revision):
    if row["current_revision"] != expected_revision:
        raise RevisionConflict("The requested report is no longer the current revision.")


def save_revision(connection, incident_id, revision, decision, now, event):
    connection.execute(
        """INSERT INTO report_revisions
           (incident_id, revision, recommended_status, exposure_paise, confidence_score, approval_reasons_json,
            report_json, created_at_utc) VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
        (incident_id, revision, decision.status, decision.exposure_paise, decision.confidence_score,
         json.dumps(decision.reasons), decision.report_json, now),
    )
    connection.execute(
        """UPDATE incidents SET status = ?, current_revision = ?, updated_at_utc = ?,
           lease_token = NULL, lease_expires_epoch = NULL WHERE incident_id = ?""",
        (decision.status, revision, now, incident_id),
    )
    record_event(connection, incident_id, event, now, revision)


class IncidentStore:
    def __init__(self, path: Path, *, clock: Callable[[], datetime] | None = None, lease_seconds: int = 300):
        if lease_seconds <= 0:
            raise ValueError("Lease duration must be positive.")
        self.path = path.resolve()
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self.lease_seconds = lease_seconds

    def _open(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path.as_uri() + "?mode=rw", uri=True, timeout=5, isolation_level=None)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA synchronous = FULL")
        return connection

    def _time(self) -> tuple[str, int]:
        now = self.clock()
        if now.utcoffset() is None:
            raise ValueError("Workflow timestamps require a timezone.")
        utc = now.astimezone(timezone.utc)
        return utc.isoformat(timespec="microseconds"), int(utc.timestamp())

    @contextmanager
    def _write(self) -> Iterator[sqlite3.Connection]:
        with closing(self._open()) as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                yield connection
                connection.execute("COMMIT")
            except BaseException:
                if connection.in_transaction:
                    connection.execute("ROLLBACK")
                raise

    def claim_ingest(self, idempotency_key: str, request_sha256: str) -> IngestClaim:
        if not isinstance(idempotency_key, str) or not idempotency_key.strip() or len(idempotency_key) > 255:
            raise ValueError("A nonempty Idempotency-Key of at most 255 characters is required.")
        if re.fullmatch(r"[0-9a-f]{64}", request_sha256) is None:
            raise ValueError("The request fingerprint must be a lowercase SHA-256 hex string.")
        with self._write() as connection:
            now, epoch = self._time()
            row = connection.execute("SELECT * FROM incidents WHERE idempotency_key = ?", (idempotency_key,)).fetchone()
            if row is not None and row["request_sha256"] != request_sha256:
                raise IdempotencyConflict("Idempotency-Key is already bound to a different request.")
            if row is not None and (row["status"] != "PROCESSING" or row["lease_expires_epoch"] > epoch):
                return IngestClaim(row["incident_id"], row["status"], None)
            token = str(uuid4())
            expiry = epoch + self.lease_seconds
            if row is None:
                incident_id = str(uuid4())
                connection.execute(
                    """INSERT INTO incidents (incident_id, idempotency_key, request_sha256, status, lease_token,
                       lease_expires_epoch, created_at_utc, updated_at_utc) VALUES (?, ?, ?, 'PROCESSING', ?, ?, ?, ?)""",
                    (incident_id, idempotency_key, request_sha256, token, expiry, now, now),
                )
                event = "CLAIMED"
            else:
                incident_id = row["incident_id"]
                connection.execute(
                    """UPDATE incidents SET lease_token = ?, lease_expires_epoch = ?, updated_at_utc = ?
                       WHERE incident_id = ?""", (token, expiry, now, incident_id)
                )
                event = "LEASE_REACQUIRED"
            record_event(connection, incident_id, event, now)
            return IngestClaim(incident_id, "PROCESSING", token)

    def store_report(self, incident_id: str, lease_token: str, report: Mapping) -> dict:
        decision = prepare_report(report)
        with self._write() as connection:
            require_processing_claim(find_incident(connection, incident_id), lease_token)
            save_revision(connection, incident_id, 1, decision, self._time()[0], "REPORT_STORED")
            return self._snapshot(connection, incident_id)

    def revise_paused_report(self, incident_id: str, expected_revision: int, report: Mapping) -> dict:
        decision = prepare_report(report)
        with self._write() as connection:
            row = find_incident(connection, incident_id)
            require_revision(row, expected_revision)
            if row["status"] != "PAUSED_HITL_REQUIRED":
                raise InvalidIncidentState("Only a paused report can be revised through this workflow.")
            save_revision(connection, incident_id, expected_revision + 1, decision, self._time()[0], "REPORT_REVISED")
            return self._snapshot(connection, incident_id)

    def mark_failed(self, incident_id: str, lease_token: str, error_code: str) -> dict:
        if re.fullmatch(r"[A-Z][A-Z0-9_]{1,79}", error_code) is None:
            raise ValueError("Failure requires a public error code, such as ERP_UNAVAILABLE.")
        with self._write() as connection:
            require_processing_claim(find_incident(connection, incident_id), lease_token)
            now = self._time()[0]
            connection.execute(
                """UPDATE incidents SET status = 'FAILED', updated_at_utc = ?, error_code = ?,
                   lease_token = NULL, lease_expires_epoch = NULL WHERE incident_id = ?""",
                (now, error_code, incident_id),
            )
            record_event(connection, incident_id, "FAILED", now)
            return self._snapshot(connection, incident_id)

    def approve(self, incident_id: str, expected_revision: int, actor: str) -> dict:
        if not isinstance(actor, str) or not actor.strip() or len(actor) > 255:
            raise ValueError("A verified actor identifier is required.")
        with self._write() as connection:
            row = find_incident(connection, incident_id)
            require_revision(row, expected_revision)
            approved = connection.execute("SELECT * FROM approvals WHERE incident_id = ?", (incident_id,)).fetchone()
            if approved is not None and approved["report_revision"] == expected_revision:
                return self._snapshot(connection, incident_id)
            if row["status"] != "PAUSED_HITL_REQUIRED":
                raise InvalidIncidentState("The incident must be awaiting human approval.")
            now = self._time()[0]
            connection.execute(
                """INSERT INTO approvals (incident_id, report_revision, approved_by, approved_at_utc)
                   VALUES (?, ?, ?, ?)""", (incident_id, expected_revision, actor.strip(), now)
            )
            connection.execute(
                "UPDATE incidents SET status = 'COMPLETED', updated_at_utc = ? WHERE incident_id = ?",
                (now, incident_id),
            )
            record_event(connection, incident_id, "APPROVED", now, expected_revision)
            return self._snapshot(connection, incident_id)

    def get(self, incident_id: str) -> dict:
        with closing(self._open()) as connection:
            return self._snapshot(connection, incident_id)

    def history(self, incident_id: str) -> list[dict]:
        with closing(self._open()) as connection:
            find_incident(connection, incident_id)
            return [dict(row) for row in connection.execute(
                """SELECT event_type, report_revision, event_at_utc FROM incident_events
                   WHERE incident_id = ? ORDER BY event_id""", (incident_id,)
            )]

    @staticmethod
    def _snapshot(connection, incident_id):
        row = connection.execute(
            """SELECT i.incident_id, i.status, i.current_revision, i.error_code, i.created_at_utc,
               i.updated_at_utc, r.report_json, r.exposure_paise, r.confidence_score, r.approval_reasons_json,
               a.approved_by, a.approved_at_utc, a.report_revision
               FROM incidents i
               LEFT JOIN report_revisions r ON r.incident_id = i.incident_id AND r.revision = i.current_revision
               LEFT JOIN approvals a ON a.incident_id = i.incident_id
               WHERE i.incident_id = ?""", (incident_id,)
        ).fetchone()
        if row is None:
            raise LookupError(f"Unknown incident {incident_id}.")
        output = dict(row)
        output["report"] = json.loads(output.pop("report_json") or "null")
        output["approval_reasons"] = json.loads(output.pop("approval_reasons_json") or "[]")
        return output
