CREATE TABLE queue_job_erasure (
    key_hash bytea PRIMARY KEY
);

-- Length-prefix the tenant so that different (tenant, key) pairs cannot alias.
CREATE FUNCTION queue_erased_job_hash(tenant text, job text)
RETURNS bytea
LANGUAGE sql STABLE
AS $$
    SELECT sha256(erasure_salt || int4send(octet_length(convert_to(tenant,'UTF8')))
                  || convert_to(tenant,'UTF8') || convert_to(job,'UTF8'))
    FROM queue_settings
$$;

-- Use a separate lock from the guard: an idempotent admission can happen while
-- a worker guards that job. Erasure takes the guard lock and this lock in order.
CREATE FUNCTION queue_check_job_admission(tenant text, job text)
RETURNS void
LANGUAGE plpgsql VOLATILE
AS $$
BEGIN
    IF current_setting('transaction_isolation') NOT IN ('read committed', 'read uncommitted') THEN
        RAISE EXCEPTION 'queue job admission requires read committed isolation' USING ERRCODE = '25000';
    END IF;
    PERFORM pg_advisory_xact_lock(hashtextextended(job,447122));
    IF EXISTS (SELECT FROM queue_job_erasure WHERE key_hash=queue_erased_job_hash(tenant,job)) THEN
        RAISE EXCEPTION 'queue job erased' USING ERRCODE = 'P0Q01';
    END IF;
END;
$$;

-- Older replicas can still admit jobs during a rollout. Enforce the tombstone
-- at INSERT as well, on the same lock and with a fresh snapshot after waiting.
CREATE FUNCTION queue_check_job_insert()
RETURNS trigger
LANGUAGE plpgsql VOLATILE
AS $$
BEGIN
    PERFORM queue_check_job_admission(NEW.uid,NEW.job_key);
    RETURN NEW;
END;
$$;

CREATE TRIGGER queue_job_admission BEFORE INSERT ON queue_jobs
FOR EACH ROW EXECUTE FUNCTION queue_check_job_insert();
