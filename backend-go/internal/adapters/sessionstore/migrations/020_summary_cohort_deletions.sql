-- SCA-7612: identifier-free count of deleted summary obligations.
-- David approved this counter and its reader on 2026-12-20. One row per
-- obligation minute holds only (bucket_minute, n): no uid, session_id or
-- conversation_id. Release applies it by migrate-only after
-- 015_summary_cohort.sql. Rollback, after reverting the report reader:
--   DROP TRIGGER sessions_summary_deletions_count ON sessions;
--   DROP TABLE session_summary_deletions;
--   DROP FUNCTION count_session_summary_deletions();
-- then remove its schema_sessionstore row.
--
-- Without 015 the trigger would fail every sessions delete at execution time,
-- on the account-deletion path. Refuse here instead, before any DDL.
DO $guard$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM information_schema.columns
                   WHERE table_schema = current_schema() AND table_name = 'sessions'
                     AND column_name = 'summary_obligated_at') THEN
        RAISE EXCEPTION 'session migration 020 requires 015_summary_cohort.sql';
    END IF;
END
$guard$;

CREATE TABLE session_summary_deletions (
    bucket_minute timestamptz PRIMARY KEY,
    n bigint NOT NULL CHECK (n > 0)
);

-- One statement-level upsert per bucket for a direct purge or a whole
-- queue_tenants cascade. The bucket is the row's own obligation minute, the
-- same expression summary_cohort.sql uses for unstamped sessions. Buckets are
-- written in ascending order so concurrent deletes take the same row locks.
-- A failed upsert fails the delete, which the purge worker retries: a delete
-- that is not counted must never look like a clean window.
--
-- queue_erase_tenant is SECURITY DEFINER with search_path = pg_catalog, pg_temp,
-- and its foreign-key cascade fires this trigger under that path. Bind the
-- counter's name to the installation schema, as 003_erase_tenant.sql does, so
-- the function never resolves it through the caller's path.
DO $ddl$
BEGIN
    EXECUTE format($fn$
        CREATE FUNCTION count_session_summary_deletions() RETURNS trigger
        LANGUAGE plpgsql AS $body$
        BEGIN
            INSERT INTO %1$I.session_summary_deletions (bucket_minute, n)
            SELECT date_bin(interval '1 minute',
                            coalesce(d.summary_obligated_at,
                                     least(d.finished_at, d.last_chunk_at + interval '10 minutes')),
                            timestamptz '2000-01-01 00:00:00+00'),
                   count(*)
            FROM deleted_sessions d
            WHERE isfinite(coalesce(d.summary_obligated_at,
                                    least(d.finished_at, d.last_chunk_at + interval '10 minutes')))
            GROUP BY 1
            ORDER BY 1
            ON CONFLICT (bucket_minute) DO UPDATE
                SET n = %1$I.session_summary_deletions.n + excluded.n;
            RETURN NULL;
        END
        $body$
        $fn$, current_schema());
END
$ddl$;

CREATE TRIGGER sessions_summary_deletions_count
    AFTER DELETE ON sessions
    REFERENCING OLD TABLE AS deleted_sessions
    FOR EACH STATEMENT
    EXECUTE FUNCTION count_session_summary_deletions();
