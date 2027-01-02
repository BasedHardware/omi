-- session_audio_age_cover (030) replaces session_audio_age. Every reader must be able to use the
-- new index first, so run a workerd built from this change or later before dropping the old one.
-- Then, on a populated installation, confirm that the covering index is valid and ready:
--
-- SELECT indisvalid AND indisready FROM pg_index WHERE indexrelid = 'session_audio_age_cover'::regclass;
--
-- and only if that is true drop the old index outside a transaction:
--
-- DROP INDEX CONCURRENTLY IF EXISTS session_audio_age;
--
-- Record this migration afterwards via manual `workerd migrate`.
SET LOCAL lock_timeout = '500ms';
DO $migration$
BEGIN
    IF NOT EXISTS (
        SELECT FROM pg_index i
        WHERE i.indexrelid = to_regclass('session_audio_age_cover')
          AND i.indrelid = 'session_chunks'::regclass
          AND i.indisvalid AND i.indisready
    ) THEN
        RAISE EXCEPTION 'session_audio_age_cover must be valid before dropping session_audio_age';
    END IF;
    IF to_regclass('session_audio_age') IS NOT NULL THEN
        IF EXISTS (SELECT FROM session_chunks) THEN
            RAISE EXCEPTION 'drop session_audio_age concurrently before migrating';
        END IF;
        DROP INDEX IF EXISTS session_audio_age;
    END IF;
END
$migration$;
