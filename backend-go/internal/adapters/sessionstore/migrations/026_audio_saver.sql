-- On a populated installation build both indexes CONCURRENTLY before migration.
-- No existing index orders complete pieces by the age of the staged object,
-- or even restricts the sessions scan to outstanding playback leases.
SET LOCAL lock_timeout = '500ms';
DO $migration$
BEGIN
    IF to_regclass('session_audio_age') IS NULL THEN
        IF EXISTS (SELECT FROM session_chunks) THEN
            RAISE EXCEPTION 'build session_audio_age concurrently before migrating';
        END IF;
        CREATE INDEX session_audio_age ON session_chunks
            ((CASE WHEN object_generation>1000000000000000 THEN to_timestamp(object_generation/1000000.0) ELSE received_at END))
            WHERE state='complete' AND result IS NOT NULL AND object_uri IS NOT NULL
              AND (audio_state IS NULL OR audio_state IN ('no_retained_text','conflict','row_sync_off','unlisted_card'));
    END IF;
    IF to_regclass('session_audio_retry') IS NULL THEN
        IF EXISTS (SELECT FROM sessions) THEN
            RAISE EXCEPTION 'build session_audio_retry concurrently before migrating';
        END IF;
        CREATE INDEX session_audio_retry ON sessions (audio_retry_at)
            WHERE audio_retry_at IS NOT NULL AND deleted_at IS NULL;
    END IF;
    IF (SELECT count(*) FROM pg_index WHERE indisvalid AND indisready AND indpred IS NOT NULL
        AND ((indexrelid='session_audio_age'::regclass AND indrelid='session_chunks'::regclass AND indexprs IS NOT NULL)
          OR (indexrelid='session_audio_retry'::regclass AND indrelid='sessions'::regclass
              AND pg_get_indexdef(indexrelid,1,true)='audio_retry_at'))) <> 2 THEN
        RAISE EXCEPTION 'invalid audio saver indexes';
    END IF;
END
$migration$;

-- One fleet-wide high-water mark. No tenant data. A backward date never reopens a day.
CREATE TABLE session_audio_spend (
    singleton boolean PRIMARY KEY CHECK (singleton),
    utc_day date NOT NULL,
    milli_usd integer NOT NULL CHECK (milli_usd > 0)
);
