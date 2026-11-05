TRACE_SCHEMA_VERSION = 1


TRACE_SCHEMA = """
CREATE TABLE IF NOT EXISTS schema_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS trace_records (
    row_number INTEGER PRIMARY KEY AUTOINCREMENT,
    trace_record_id TEXT NOT NULL UNIQUE,
    category TEXT NOT NULL,
    name TEXT NOT NULL,
    severity TEXT NOT NULL,
    source_component TEXT NOT NULL,
    run_id TEXT,
    invocation_id TEXT,
    event_id TEXT,
    snapshot_id TEXT,
    tool_call_id TEXT,
    generation INTEGER,
    occurred_at TEXT NOT NULL,
    recorded_at TEXT NOT NULL,
    payload_codec TEXT NOT NULL,
    payload BLOB NOT NULL,
    payload_sha256 TEXT NOT NULL,
    payload_bytes INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_trace_run
ON trace_records(run_id, row_number);
CREATE INDEX IF NOT EXISTS idx_trace_invocation
ON trace_records(invocation_id, row_number);
CREATE INDEX IF NOT EXISTS idx_trace_category
ON trace_records(category, row_number);
CREATE INDEX IF NOT EXISTS idx_trace_event
ON trace_records(event_id, row_number);
CREATE INDEX IF NOT EXISTS idx_trace_snapshot
ON trace_records(snapshot_id);

CREATE TABLE IF NOT EXISTS prompt_snapshots (
    snapshot_id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL,
    invocation_id TEXT NOT NULL UNIQUE,
    root_event_id TEXT NOT NULL,
    trigger_event_id TEXT NOT NULL,
    work_mode_id INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    system_prompt_hash TEXT NOT NULL,
    messages_hash TEXT NOT NULL,
    payload_codec TEXT NOT NULL,
    payload BLOB NOT NULL,
    payload_sha256 TEXT NOT NULL,
    payload_bytes INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_prompt_snapshot_run
ON prompt_snapshots(run_id, created_at, snapshot_id);
CREATE INDEX IF NOT EXISTS idx_prompt_snapshot_created
ON prompt_snapshots(created_at, snapshot_id);
"""
