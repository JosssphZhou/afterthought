BEGIN IMMEDIATE;
CREATE TABLE IF NOT EXISTS control_state (
    id INTEGER PRIMARY KEY CHECK(id = 1),
    paused INTEGER NOT NULL DEFAULT 0,
    generation INTEGER NOT NULL DEFAULT 0
);
INSERT OR IGNORE INTO control_state(id) VALUES (1);
CREATE TABLE IF NOT EXISTS spool_skip_ranges (
    started REAL NOT NULL, ended REAL
);
CREATE TABLE IF NOT EXISTS turn_events (
    source_id TEXT NOT NULL,
    event_id TEXT NOT NULL,
    source_type TEXT NOT NULL,
    occurred_at REAL NOT NULL,
    project TEXT NOT NULL,
    content_digest TEXT NOT NULL,
    PRIMARY KEY (source_id, event_id)
);
CREATE TABLE IF NOT EXISTS source_cursors (
    source_id TEXT PRIMARY KEY,
    cursor TEXT NOT NULL,
    updated_at REAL NOT NULL,
    processed INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS source_refs (
    ref TEXT PRIMARY KEY,
    source_id TEXT NOT NULL,
    event_id TEXT NOT NULL,
    locator_uri TEXT NOT NULL,
    FOREIGN KEY(source_id, event_id) REFERENCES turn_events ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS source_event ON source_refs(source_id, event_id);
CREATE TABLE IF NOT EXISTS observations (
    ref TEXT PRIMARY KEY REFERENCES source_refs ON DELETE CASCADE,
    project TEXT NOT NULL,
    occurred_at REAL NOT NULL,
    kind TEXT NOT NULL,
    topic TEXT NOT NULL,
    topic_key TEXT NOT NULL,
    summary TEXT NOT NULL,
    details TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS timeline ON observations(project, topic_key, occurred_at);
CREATE TABLE IF NOT EXISTS revoked_sources (
    source_id TEXT PRIMARY KEY,
    revoked_at REAL NOT NULL,
    removed INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS failure_logs (
    source_id TEXT NOT NULL, occurred_at REAL NOT NULL,
    category TEXT NOT NULL, retry_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS audit_log (
    occurred_at REAL NOT NULL, action TEXT NOT NULL, source_id TEXT, count INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS projects (
    project TEXT PRIMARY KEY,
    revision INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS feedback_entries (
    project TEXT NOT NULL,
    topic_key TEXT NOT NULL,
    action TEXT NOT NULL,
    occurred_at REAL NOT NULL,
    until_at REAL,
    evidence_ref TEXT REFERENCES source_refs ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS feedback_scope ON feedback_entries(project, topic_key, occurred_at);

-- Current detector projections, including held candidates and their evidence.
CREATE TABLE IF NOT EXISTS evaluations (
    project TEXT NOT NULL, content_id TEXT NOT NULL,
    kind TEXT NOT NULL, topic TEXT NOT NULL,
    reason TEXT NOT NULL, priority INTEGER NOT NULL,
    PRIMARY KEY(project, content_id)
);
CREATE TABLE IF NOT EXISTS reminder_targets (
    project TEXT NOT NULL, content_id TEXT NOT NULL,
    ref TEXT NOT NULL REFERENCES source_refs ON DELETE CASCADE,
    PRIMARY KEY(project, content_id, ref),
    FOREIGN KEY(project, content_id) REFERENCES evaluations ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS transitions (
    project TEXT NOT NULL, occurred_at REAL NOT NULL,
    content_id TEXT NOT NULL, previous TEXT, current TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS prebrief_packs (
    project TEXT PRIMARY KEY, revision INTEGER NOT NULL,
    prepared_at REAL NOT NULL, expires_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS prebrief_items (
    project TEXT NOT NULL REFERENCES prebrief_packs ON DELETE CASCADE,
    position INTEGER NOT NULL, content_id TEXT NOT NULL, summary TEXT NOT NULL,
    occurred_at REAL NOT NULL,
    PRIMARY KEY(project, position),
    FOREIGN KEY(project, content_id) REFERENCES evaluations ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS prebrief_invalidations (
    project TEXT NOT NULL, occurred_at REAL NOT NULL, reason TEXT NOT NULL
);
PRAGMA user_version = 1;
COMMIT;
