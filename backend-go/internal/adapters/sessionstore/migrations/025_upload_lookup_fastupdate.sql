-- Upload polls would otherwise scan the GIN pending list on every lookup. Where the
-- option is already set this takes no lock.
SET LOCAL lock_timeout = '2s';
DO $migration$
BEGIN
    IF NOT EXISTS (SELECT FROM pg_class WHERE oid='session_upload_lookup'::regclass AND 'fastupdate=off'=ANY(reloptions)) THEN
        ALTER INDEX session_upload_lookup SET (fastupdate = off);
    END IF;
END
$migration$;
