ALTER TABLE sessions ADD COLUMN summary_retry_at timestamptz;
CREATE INDEX session_summary_due ON sessions (COALESCE(summary_retry_at, last_chunk_at), uid, session_id)
    WHERE deleted_at IS NULL AND summary_at IS NULL AND conversation_id IS NOT NULL;
