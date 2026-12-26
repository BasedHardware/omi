-- Before manual migration on an existing installation, run outside a transaction:
-- CREATE INDEX CONCURRENTLY queue_jobs_audio_due ON queue_jobs (audio_seconds, ready_at)
-- WHERE audio_seconds>0 AND ready_at IS NOT NULL;
DO $migration$
BEGIN
    IF to_regclass('queue_jobs_audio_due') IS NULL THEN
        IF EXISTS (SELECT FROM queue_jobs) THEN
            RAISE EXCEPTION 'build queue_jobs_audio_due concurrently before migrating';
        END IF;
        CREATE INDEX queue_jobs_audio_due ON queue_jobs (audio_seconds, ready_at)
            WHERE audio_seconds>0 AND ready_at IS NOT NULL;
    END IF;
    IF NOT EXISTS (SELECT FROM pg_index WHERE indexrelid='queue_jobs_audio_due'::regclass
        AND indrelid='queue_jobs'::regclass AND indisvalid AND indisready
        AND indpred IS NOT NULL AND pg_get_indexdef(indexrelid,1,true)='audio_seconds') THEN
        RAISE EXCEPTION 'invalid queue_jobs_audio_due index';
    END IF;
END
$migration$;
