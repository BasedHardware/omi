ALTER TABLE sessions
    ADD COLUMN target_conversation_id text COLLATE "C" NOT NULL DEFAULT '',
    ADD COLUMN empty_at timestamptz;
CREATE INDEX session_explicit_target ON sessions(uid,target_conversation_id) WHERE target_conversation_id<>'';

ALTER TABLE session_chunks
    ADD COLUMN attempts integer NOT NULL DEFAULT 0 CHECK (attempts >= 0),
    ADD COLUMN allowance_deadline timestamptz;
CREATE INDEX session_unfunded_expiry ON session_chunks(allowance_deadline)
    WHERE state='pending' AND allowance_deadline IS NOT NULL;
