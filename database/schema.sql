-- ════════════════════════════════════════════════════════════
--  PhytoScan — Database Schema
--  Engine: SQLite 3
-- ════════════════════════════════════════════════════════════

PRAGMA foreign_keys = ON;
PRAGMA journal_mode = WAL;   -- better concurrent read performance

-- ── uploads ──────────────────────────────────────────────────
-- One row per unique file (deduplicated by SHA-256 hash).
-- Multiple scans can reference the same upload if the user
-- uploads the same photo twice.
CREATE TABLE IF NOT EXISTS uploads (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    sha256        TEXT    NOT NULL UNIQUE,          -- hex digest
    filename      TEXT    NOT NULL,                 -- stored filename on disk
    original_name TEXT    NOT NULL,                 -- original name from user
    filepath      TEXT    NOT NULL,                 -- relative path: static/uploads/<filename>
    file_size_kb  REAL    NOT NULL,
    mime_type     TEXT    NOT NULL DEFAULT 'image/jpeg',
    uploaded_at   TEXT    NOT NULL DEFAULT (datetime('now'))
);

CREATE INDEX IF NOT EXISTS idx_uploads_sha256 ON uploads(sha256);
CREATE INDEX IF NOT EXISTS idx_uploads_uploaded_at ON uploads(uploaded_at);


-- ── scans ─────────────────────────────────────────────────────
-- One row per /analyze call. Stores the full classification
-- result so history can be replayed without re-running the model.
CREATE TABLE IF NOT EXISTS scans (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    upload_id       INTEGER NOT NULL REFERENCES uploads(id) ON DELETE CASCADE,
    crop            TEXT    NOT NULL,
    disease_id      TEXT    NOT NULL,
    disease_name    TEXT    NOT NULL,
    confidence      REAL    NOT NULL,               -- 0–100
    affected_area   REAL    NOT NULL DEFAULT 0.0,   -- percentage
    severity        TEXT    NOT NULL DEFAULT 'Unknown',
    model_source    TEXT    NOT NULL DEFAULT 'mock', -- 'vgg16' | 'mock'
    top3_json       TEXT,                           -- JSON array of top-3 predictions
    latitude        REAL,                           -- optional, only if the user opts in
    longitude       REAL,                           -- optional, only if the user opts in
    scanned_at      TEXT    NOT NULL DEFAULT (datetime('now'))
);

CREATE INDEX IF NOT EXISTS idx_scans_crop        ON scans(crop);
CREATE INDEX IF NOT EXISTS idx_scans_disease_id  ON scans(disease_id);
CREATE INDEX IF NOT EXISTS idx_scans_scanned_at  ON scans(scanned_at);
CREATE INDEX IF NOT EXISTS idx_scans_upload_id   ON scans(upload_id);
-- (idx_scans_location is created by _migrate() in db.py, after the
--  latitude/longitude columns are guaranteed to exist.)


-- ── diseases ──────────────────────────────────────────────────
-- Reference table seeded once from data/disease_db.json.
-- Queried at inference time instead of in-memory dict.
CREATE TABLE IF NOT EXISTS diseases (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    crop        TEXT NOT NULL,
    disease_id  TEXT NOT NULL,
    name        TEXT NOT NULL,
    pathogen    TEXT NOT NULL DEFAULT 'Unknown',
    severity    TEXT NOT NULL DEFAULT 'Unknown',
    symptoms    TEXT NOT NULL DEFAULT '',
    treatment   TEXT NOT NULL DEFAULT '[]',    -- JSON array
    prevention  TEXT NOT NULL DEFAULT '[]',    -- JSON array
    color       TEXT NOT NULL DEFAULT '#95a5a6',
    UNIQUE (crop, disease_id)
);

CREATE INDEX IF NOT EXISTS idx_diseases_crop       ON diseases(crop);
CREATE INDEX IF NOT EXISTS idx_diseases_disease_id ON diseases(disease_id);


-- ── food_security ────────────────────────────────────────────
-- One row per crop. Also seeded from disease_db.json.
CREATE TABLE IF NOT EXISTS food_security (
    crop                    TEXT PRIMARY KEY,
    global_production_mt    REAL,
    countries_dependent     INTEGER,
    caloric_contribution_pct REAL,
    annual_loss_pct         REAL,
    annual_loss_billion_usd REAL,
    key_stat                TEXT,
    region                  TEXT,
    yield_potential_t_ha    REAL,
    average_yield_t_ha      REAL
);
