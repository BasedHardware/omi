-- Frozen from the last v1 build (origin/main before SCA-9544): what it runs on every open. Never edit.
CREATE TABLE IF NOT EXISTS wals(
        row_key TEXT PRIMARY KEY NOT NULL,
        wal_id TEXT NOT NULL,
        status TEXT NOT NULL,
        storage TEXT NOT NULL,
        owner_uid TEXT,
        file_path TEXT,
        timer_start INTEGER NOT NULL,
        seconds INTEGER NOT NULL,
        synced_at INTEGER NOT NULL,
        hold_for_user INTEGER NOT NULL,
        audio_evidence TEXT,
        sync_job_id TEXT,
        conversation_id TEXT,
        capture_root TEXT,
        storage_total_bytes INTEGER NOT NULL,
        resident INTEGER NOT NULL,
        updated_at INTEGER NOT NULL,
        seq INTEGER NOT NULL,
        payload_json TEXT NOT NULL) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS wals_seq ON wals(seq);
CREATE INDEX IF NOT EXISTS wals_working_set ON wals(owner_uid, resident, timer_start DESC);
CREATE INDEX IF NOT EXISTS wals_terminal_recent ON wals(resident, timer_start DESC);
CREATE INDEX IF NOT EXISTS wals_file_path ON wals(file_path);
CREATE INDEX IF NOT EXISTS wals_retention ON wals(synced_at) WHERE status='synced' AND storage='disk' AND hold_for_user=0 AND file_path IS NOT NULL;
CREATE INDEX IF NOT EXISTS wals_wal_id ON wals(wal_id);
CREATE INDEX IF NOT EXISTS wals_sync_job ON wals(sync_job_id);
CREATE INDEX IF NOT EXISTS wals_conversation ON wals(conversation_id);
CREATE INDEX IF NOT EXISTS wals_capture_root ON wals(capture_root);
CREATE TABLE IF NOT EXISTS pendant_custody_checkpoints(
        device_id TEXT PRIMARY KEY NOT NULL,
        version INTEGER NOT NULL,
        payload_json TEXT NOT NULL,
        updated_at INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY NOT NULL, value TEXT NOT NULL);
INSERT OR IGNORE INTO meta(key, value) VALUES('schema_version', '1');
