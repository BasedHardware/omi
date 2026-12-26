-- Before manual migration on an existing installation, run outside a transaction:
-- CREATE INDEX CONCURRENTLY session_cover_candidates ON session_chunks (uid, capture_start_s, chunk_key)
-- WHERE (state='pending' AND (ready_at='infinity' OR allowance_deadline IS NOT NULL)) OR state='failed';
DO $migration$
BEGIN
    IF to_regclass('session_cover_candidates') IS NULL THEN
        IF EXISTS (SELECT FROM session_chunks) THEN
            RAISE EXCEPTION 'build session_cover_candidates concurrently before migrating';
        END IF;
        CREATE INDEX session_cover_candidates ON session_chunks (uid, capture_start_s, chunk_key)
            WHERE (state='pending' AND (ready_at='infinity' OR allowance_deadline IS NOT NULL)) OR state='failed';
    END IF;
    IF NOT EXISTS (SELECT FROM pg_index WHERE indexrelid='session_cover_candidates'::regclass
        AND indrelid='session_chunks'::regclass AND indisvalid AND indisready
        AND indpred IS NOT NULL AND pg_get_indexdef(indexrelid,1,true)='uid') THEN
        RAISE EXCEPTION 'invalid session_cover_candidates index';
    END IF;
END
$migration$;
