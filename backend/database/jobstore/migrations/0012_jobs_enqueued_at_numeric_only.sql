-- contract: #24960 the jobs.enqueued_at projection cast every JSON value to float8, so a retained legacy
-- job whose enqueued_at is a boolean (accepted by Firestore and the simulator) could not be written at all.
-- Postgres 16 cannot change a generated expression in place, so the column and the five indexes that read
-- it are rebuilt. Only JSON numbers project; any other value projects NULL ("unknown age"), which the
-- drainer already treats as young. The document itself is unchanged and still round-trips byte-faithfully.
ALTER TABLE jobs DROP COLUMN enqueued_at;
ALTER TABLE jobs ADD COLUMN enqueued_at float8 GENERATED ALWAYS AS (
    CASE WHEN jsonb_typeof(doc->'enqueued_at') = 'number' THEN (doc->>'enqueued_at')::float8 END
) STORED;
CREATE INDEX jobs_due_result    ON jobs (namespace, enqueued_at, key)  WHERE state = 'result_ready';
CREATE INDEX jobs_age_ready     ON jobs (namespace, priority, enqueued_at) WHERE state = 'ready';
CREATE INDEX jobs_age_pending   ON jobs (namespace, priority, enqueued_at) WHERE merge_pending;
CREATE INDEX jobs_due_result_c  ON jobs (namespace, enqueued_at, key COLLATE "C")  WHERE state = 'result_ready';
CREATE INDEX jobs_pending_age_c ON jobs (namespace, priority, enqueued_at, key COLLATE "C") WHERE merge_pending;
