-- Before manual migration on an existing installation, run outside a transaction:
-- CREATE INDEX CONCURRENTLY session_second_error_due ON session_chunks (ready_at)
-- WHERE state='failed' AND metadata ? 'second_error_due';
SET LOCAL lock_timeout = '500ms';
DO $migration$
BEGIN
    IF to_regclass('session_second_error_due') IS NULL THEN
        IF EXISTS (SELECT FROM session_chunks) THEN
            RAISE EXCEPTION 'build session_second_error_due concurrently before migrating';
        END IF;
        CREATE INDEX session_second_error_due ON session_chunks (ready_at)
            WHERE state='failed' AND metadata ? 'second_error_due';
    END IF;
    IF NOT EXISTS (SELECT FROM pg_index WHERE indexrelid='session_second_error_due'::regclass
        AND indrelid='session_chunks'::regclass AND indisvalid AND indisready
        AND indpred IS NOT NULL AND pg_get_indexdef(indexrelid,1,true)='ready_at') THEN
        RAISE EXCEPTION 'invalid session_second_error_due index';
    END IF;
END
$migration$;

-- No owner or piece identifier. Erasing a tenant must not refund the fleet.
CREATE TABLE session_second_error_budget (
    opened_at timestamptz NOT NULL,
    seconds double precision NOT NULL CHECK (seconds > 0 AND seconds <= 7200)
);
