-- Before manual migration on an existing installation, run outside a transaction:
-- CREATE INDEX CONCURRENTLY session_speech_due ON session_chunks (uid, capture_start_s, chunk_key)
-- WHERE state='complete' AND metadata ? 'speech_due';
DO $migration$
BEGIN
    IF to_regclass('session_speech_due') IS NULL THEN
        IF EXISTS (SELECT FROM session_chunks) THEN
            RAISE EXCEPTION 'build session_speech_due concurrently before migrating';
        END IF;
        CREATE INDEX session_speech_due ON session_chunks (uid, capture_start_s, chunk_key)
            WHERE state='complete' AND metadata ? 'speech_due';
    END IF;
    IF NOT EXISTS (SELECT FROM pg_index WHERE indexrelid='session_speech_due'::regclass
        AND indrelid='session_chunks'::regclass AND indisvalid AND indisready
        AND indpred IS NOT NULL AND pg_get_indexdef(indexrelid,1,true)='uid') THEN
        RAISE EXCEPTION 'invalid session_speech_due index';
    END IF;
END
$migration$;
