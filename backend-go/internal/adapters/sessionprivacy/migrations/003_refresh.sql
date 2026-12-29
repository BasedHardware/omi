CREATE TABLE IF NOT EXISTS session_privacy_refresh (
    singleton boolean PRIMARY KEY CHECK (singleton),
    due_at timestamptz NOT NULL
);
INSERT INTO session_privacy_refresh VALUES (true, clock_timestamp()) ON CONFLICT DO NOTHING;
CREATE INDEX IF NOT EXISTS session_privacy_active_chunks ON session_chunks(uid)
    WHERE state IN ('pending','reserved');
CREATE INDEX IF NOT EXISTS session_privacy_unpublished ON sessions(uid)
    WHERE deleted_at IS NULL AND (dirty_since IS NOT NULL OR conversation_id IS NULL);
