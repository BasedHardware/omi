-- Before manual migration on an existing installation, run outside a transaction:
-- CREATE INDEX CONCURRENTLY session_unsettled_free ON session_chunks (uid)
-- WHERE state IN ('complete','failed') AND metadata->>'free_period' IS NOT NULL AND NOT COALESCE(metadata ? 'free_settled',false);
DO $migration$
BEGIN
    IF to_regclass('session_unsettled_free') IS NULL THEN
        IF EXISTS (SELECT FROM session_chunks) THEN
            RAISE EXCEPTION 'build session_unsettled_free concurrently before migrating';
        END IF;
        CREATE INDEX session_unsettled_free ON session_chunks (uid)
            WHERE state IN ('complete','failed') AND metadata->>'free_period' IS NOT NULL AND NOT COALESCE(metadata ? 'free_settled',false);
    END IF;
    IF NOT EXISTS (SELECT FROM pg_index WHERE indexrelid='session_unsettled_free'::regclass
        AND indrelid='session_chunks'::regclass AND indisvalid AND indisready
        AND indpred IS NOT NULL AND pg_get_indexdef(indexrelid,1,true)='uid') THEN
        RAISE EXCEPTION 'invalid session_unsettled_free index';
    END IF;
END
$migration$;
