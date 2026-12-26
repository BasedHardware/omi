-- Use only after confirming 024 changed the previously unset local limit.
BEGIN;
SET LOCAL lock_timeout = '2s';
SET LOCAL statement_timeout = '3s';
DO $reset$
BEGIN
    IF NOT EXISTS (SELECT FROM pg_catalog.pg_index i
                   JOIN pg_catalog.pg_class c ON c.oid = i.indexrelid
                   WHERE i.indexrelid = 'public.session_upload_lookup'::regclass
                     AND i.indrelid = 'public.session_chunks'::regclass
                     AND i.indisvalid AND i.indisready AND i.indislive
                     AND c.reloptions @> ARRAY['gin_pending_list_limit=256']) THEN
        RAISE EXCEPTION 'unexpected session_upload_lookup state';
    END IF;
    ALTER INDEX public.session_upload_lookup RESET (gin_pending_list_limit);
END
$reset$;
COMMIT;
