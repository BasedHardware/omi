-- The cascading delete also needs completed jobs. Before manual migration
-- on an existing installation, run outside a transaction:
-- CREATE INDEX CONCURRENTLY queue_jobs_tenant ON queue_jobs (uid);
DO $migration$
BEGIN
    IF to_regclass('queue_jobs_tenant') IS NULL THEN
        IF EXISTS (SELECT FROM queue_jobs) THEN
            RAISE EXCEPTION 'build queue_jobs_tenant concurrently before migrating';
        END IF;
        CREATE INDEX queue_jobs_tenant ON queue_jobs (uid);
    END IF;
    IF NOT EXISTS (SELECT FROM pg_index WHERE indexrelid='queue_jobs_tenant'::regclass
        AND indrelid='queue_jobs'::regclass AND indisvalid AND indisready
        AND indpred IS NULL AND pg_get_indexdef(indexrelid,1,true)='uid') THEN
        RAISE EXCEPTION 'invalid queue_jobs_tenant index';
    END IF;
END
$migration$;
