BEGIN IMMEDIATE;

CREATE TABLE IF NOT EXISTS incidents (
    incident_id TEXT PRIMARY KEY,
    idempotency_key TEXT NOT NULL UNIQUE CHECK (length(idempotency_key) BETWEEN 1 AND 255),
    request_sha256 TEXT NOT NULL CHECK (length(request_sha256) = 64),
    status TEXT NOT NULL CHECK (status IN ('PROCESSING', 'PAUSED_HITL_REQUIRED', 'COMPLETED', 'FAILED')),
    current_revision INTEGER,
    lease_token TEXT,
    lease_expires_epoch INTEGER,
    error_code TEXT,
    created_at_utc TEXT NOT NULL,
    updated_at_utc TEXT NOT NULL,
    CHECK (current_revision IS NULL OR current_revision > 0),
    CHECK (
        (status = 'PROCESSING' AND current_revision IS NULL AND lease_token IS NOT NULL
         AND lease_expires_epoch IS NOT NULL AND error_code IS NULL)
        OR
        (status IN ('PAUSED_HITL_REQUIRED', 'COMPLETED') AND current_revision IS NOT NULL AND lease_token IS NULL
         AND lease_expires_epoch IS NULL AND error_code IS NULL)
        OR
        (status = 'FAILED' AND current_revision IS NULL AND lease_token IS NULL
         AND lease_expires_epoch IS NULL AND error_code IS NOT NULL)
    ),
    FOREIGN KEY (incident_id, current_revision) REFERENCES report_revisions (incident_id, revision)
);

CREATE TABLE IF NOT EXISTS report_revisions (
    incident_id TEXT NOT NULL REFERENCES incidents,
    revision INTEGER NOT NULL CHECK (revision > 0),
    recommended_status TEXT NOT NULL CHECK (recommended_status IN ('PAUSED_HITL_REQUIRED', 'COMPLETED')),
    exposure_paise INTEGER NOT NULL CHECK (exposure_paise >= 0),
    confidence_score TEXT NOT NULL,
    approval_reasons_json TEXT NOT NULL CHECK (json_valid(approval_reasons_json)),
    report_json TEXT NOT NULL CHECK (json_valid(report_json)),
    created_at_utc TEXT NOT NULL,
    PRIMARY KEY (incident_id, revision)
);

CREATE TABLE IF NOT EXISTS approvals (
    incident_id TEXT PRIMARY KEY,
    report_revision INTEGER NOT NULL,
    approved_by TEXT NOT NULL CHECK (length(trim(approved_by)) > 0),
    approved_at_utc TEXT NOT NULL,
    FOREIGN KEY (incident_id, report_revision) REFERENCES report_revisions (incident_id, revision)
);

CREATE TABLE IF NOT EXISTS incident_events (
    event_id INTEGER PRIMARY KEY,
    incident_id TEXT NOT NULL REFERENCES incidents,
    event_type TEXT NOT NULL CHECK (
        event_type IN ('CLAIMED', 'LEASE_REACQUIRED', 'REPORT_STORED', 'REPORT_REVISED', 'APPROVED', 'FAILED')
    ),
    report_revision INTEGER,
    event_at_utc TEXT NOT NULL,
    FOREIGN KEY (incident_id, report_revision) REFERENCES report_revisions (incident_id, revision)
);

CREATE INDEX IF NOT EXISTS incidents_status_updated ON incidents (status, updated_at_utc);
CREATE INDEX IF NOT EXISTS incident_events_by_incident ON incident_events (incident_id, event_id);

CREATE TRIGGER IF NOT EXISTS prevent_snapshot_update
BEFORE UPDATE ON report_revisions
BEGIN
    SELECT RAISE(ABORT, 'A saved report must be revised by appending a new snapshot.');
END;

PRAGMA application_id = 1397180740;
PRAGMA user_version = 1;
COMMIT;
