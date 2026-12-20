-- The guard is what proves a claim before a call leaves the process. Its fence is the
-- claim's token, like every other write: a lease whose deadline passed still belongs to the
-- holder until another claim takes the job over, and a takeover issues a new token. The job
-- lock this function takes is the same one a claim needs, so an overlapping takeover cannot
-- start while the guard holds it. See internal/queue/README.md, "The erasure contract".
CREATE OR REPLACE FUNCTION queue_acquire_guard(tenant text, job text, token bigint)
RETURNS boolean
LANGUAGE plpgsql VOLATILE
AS $$
BEGIN
    PERFORM pg_advisory_lock_shared(hashtextextended(tenant,447119));
    PERFORM pg_advisory_lock(hashtextextended(job,447120));
    RETURN EXISTS (
        SELECT 1 FROM queue_jobs
        WHERE job_key=job AND uid=tenant AND lease_token=token
          AND state='leased'
    );
END;
$$;
