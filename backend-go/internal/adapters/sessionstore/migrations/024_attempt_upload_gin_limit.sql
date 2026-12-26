-- Optional tuning, never needed for correctness. The receipt records the
-- bounded attempt. Inspect pg_class.reloptions to verify the effective value.
SET LOCAL lock_timeout = '2s';
SET LOCAL statement_timeout = '3s';
DO $tune$
DECLARE
    opts text[];
BEGIN
    SELECT c.reloptions INTO STRICT opts
    FROM pg_catalog.pg_index i
    JOIN pg_catalog.pg_class c ON c.oid = i.indexrelid
    JOIN pg_catalog.pg_am am ON am.oid = c.relam
    WHERE i.indexrelid = 'public.session_upload_lookup'::regclass
      AND i.indrelid = 'public.session_chunks'::regclass
      AND i.indisvalid AND i.indisready AND i.indislive
      AND i.indpred IS NULL AND i.indnatts = 1 AND am.amname = 'gin'
      AND pg_catalog.pg_get_indexdef(i.indexrelid, 1, true) = 'upload_ids';

    IF EXISTS (SELECT FROM pg_catalog.pg_options_to_table(opts)
               WHERE option_name = 'gin_pending_list_limit'
                  OR (option_name = 'fastupdate' AND NOT option_value::boolean)) THEN
        RAISE EXCEPTION 'unexpected session_upload_lookup options';
    END IF;
    ALTER INDEX public.session_upload_lookup SET (gin_pending_list_limit = 256);
END
$tune$;
