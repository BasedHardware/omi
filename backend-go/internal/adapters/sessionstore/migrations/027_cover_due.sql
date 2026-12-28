-- Before manual migration on an existing installation, run outside a transaction:
-- CREATE INDEX CONCURRENTLY session_cover_due ON session_chunks (uid)
-- WHERE state='failed' AND kind='external_upload' AND settled_at>=allowance_deadline AND authorized_at IS NULL AND result IS NULL AND object_uri IS NOT NULL;
SET LOCAL lock_timeout = '500ms';
DO $migration$
BEGIN
    IF to_regclass('session_cover_due') IS NULL THEN
        IF EXISTS (SELECT FROM session_chunks) THEN
            RAISE EXCEPTION 'build session_cover_due concurrently before migrating';
        END IF;
        CREATE INDEX IF NOT EXISTS session_cover_due ON session_chunks (uid)
            WHERE state='failed' AND kind='external_upload' AND settled_at>=allowance_deadline AND authorized_at IS NULL AND result IS NULL AND object_uri IS NOT NULL;
    END IF;
    IF NOT EXISTS (SELECT FROM pg_index WHERE indexrelid='session_cover_due'::regclass
        AND indrelid='session_chunks'::regclass AND indisvalid AND indisready
        AND indnatts = 1 AND pg_get_indexdef(indexrelid,1,true)='uid'
        AND pg_get_expr(indpred,indrelid)='((state = ''failed''::text) AND (kind = ''external_upload''::text) AND (settled_at >= allowance_deadline) AND (authorized_at IS NULL) AND (result IS NULL) AND (object_uri IS NOT NULL))') THEN
        RAISE EXCEPTION 'invalid session_cover_due index';
    END IF;
END
$migration$;
