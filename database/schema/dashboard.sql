BEGIN;

CREATE TABLE IF NOT EXISTS incidents(id TEXT PRIMARY KEY,status TEXT,request TEXT,facts TEXT,report TEXT);

CREATE TABLE IF NOT EXISTS idem(key TEXT PRIMARY KEY,incident_id TEXT);

CREATE TABLE IF NOT EXISTS linked_idem(key TEXT PRIMARY KEY,incident_id TEXT);

CREATE TABLE IF NOT EXISTS sample_replies(
    incident_id TEXT PRIMARY KEY, plan TEXT NOT NULL, plan_hash TEXT NOT NULL, approved_at_utc TEXT
);

CREATE TABLE IF NOT EXISTS audit(id INTEGER PRIMARY KEY,event TEXT,details TEXT);

COMMIT;
