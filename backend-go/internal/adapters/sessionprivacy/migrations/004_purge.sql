CREATE TABLE IF NOT EXISTS session_privacy_purges (
    uid text COLLATE "C" NOT NULL,
    conversation_id text COLLATE "C" NOT NULL DEFAULT '',
    enqueued_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    retry_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    inferred boolean NOT NULL DEFAULT false,
    fenced_at timestamptz,
    finished_at timestamptz,
    capture_start_s double precision,
    capture_end_s double precision,
    PRIMARY KEY (uid, conversation_id)
);
CREATE INDEX IF NOT EXISTS session_privacy_purges_due ON session_privacy_purges(retry_at, enqueued_at)
    WHERE finished_at IS NULL;
CREATE INDEX IF NOT EXISTS session_privacy_purges_age ON session_privacy_purges(enqueued_at)
    WHERE finished_at IS NULL;

-- Publication records a missing or deleted Firestore target on the session.
-- Queue its cleanup in that commit, including when the HTTP notice was lost.
CREATE OR REPLACE FUNCTION queue_session_privacy_purge() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NOT EXISTS (SELECT FROM session_privacy_purges
                   WHERE uid=NEW.uid AND conversation_id='' AND finished_at IS NULL) THEN
        INSERT INTO session_privacy_purges(uid, conversation_id, inferred)
        VALUES (NEW.uid, NEW.conversation_id, true) ON CONFLICT DO NOTHING;
    END IF;
    RETURN NEW;
END;
$$;
CREATE OR REPLACE TRIGGER session_privacy_deleted AFTER UPDATE OF deleted_at ON sessions
    FOR EACH ROW WHEN (OLD.deleted_at IS NULL AND NEW.deleted_at IS NOT NULL AND NEW.conversation_id IS NOT NULL)
    EXECUTE FUNCTION queue_session_privacy_purge();
