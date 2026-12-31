-- On a populated installation, build the covering index CONCURRENTLY outside a transaction
-- AFTER resizing prod-jobs disk to 250 GB and while go-playback-saver is at 0 pods:
--
-- CREATE INDEX CONCURRENTLY IF NOT EXISTS session_audio_age_cover ON session_chunks
--     ((CASE WHEN object_generation>1000000000000000 THEN to_timestamp(object_generation/1000000.0) ELSE received_at END))
--     INCLUDE (uid, session_id, result_revision, object_generation, received_at)
--     WHERE state='complete' AND result IS NOT NULL AND object_uri IS NOT NULL
--       AND staging_purge_at IS NULL AND NOT COALESCE(metadata ? 'phone_retry_blocked', false)
--       AND (audio_state IS NULL OR audio_state IN ('no_retained_text','conflict','row_sync_off','unlisted_card'));
--
-- Verify pg_index.indisvalid = true before recording this migration via manual `workerd migrate`.
-- A small follow-up migration can drop the superseded non-covering session_audio_age index once
-- session_audio_age_cover is verified valid in production.
SET LOCAL lock_timeout = '500ms';
DO $migration$
BEGIN
    IF to_regclass('session_audio_age_cover') IS NULL THEN
        IF EXISTS (SELECT FROM session_chunks) THEN
            RAISE EXCEPTION 'build session_audio_age_cover concurrently before migrating';
        END IF;
        IF NOT EXISTS (
            SELECT FROM pg_attribute
            WHERE attrelid = 'session_chunks'::regclass AND attname = 'staging_purge_at' AND NOT attisdropped
        ) THEN
            ALTER TABLE session_chunks ADD COLUMN staging_purge_at timestamptz;
        END IF;
        CREATE INDEX IF NOT EXISTS session_audio_age_cover ON session_chunks
            ((CASE WHEN object_generation>1000000000000000 THEN to_timestamp(object_generation/1000000.0) ELSE received_at END))
            INCLUDE (uid, session_id, result_revision, object_generation, received_at)
            WHERE state='complete' AND result IS NOT NULL AND object_uri IS NOT NULL
              AND staging_purge_at IS NULL AND NOT COALESCE(metadata ? 'phone_retry_blocked', false)
              AND (audio_state IS NULL OR audio_state IN ('no_retained_text','conflict','row_sync_off','unlisted_card'));
    END IF;
    IF NOT EXISTS (
        SELECT FROM pg_index i
        JOIN pg_class c ON c.oid = i.indexrelid
        JOIN pg_am am ON am.oid = c.relam
        WHERE i.indexrelid = 'session_audio_age_cover'::regclass
          AND i.indrelid = 'session_chunks'::regclass
          AND am.amname = 'btree'
          AND i.indisvalid AND i.indisready
          AND i.indnkeyatts = 1 AND i.indnatts = 6
          AND regexp_replace(pg_get_indexdef(i.indexrelid, 1, true), '\s+', ' ', 'g') =
              '( CASE WHEN object_generation > ''1000000000000000''::bigint THEN to_timestamp((object_generation::numeric / 1000000.0)::double precision) ELSE received_at END)'
          AND pg_get_indexdef(i.indexrelid, 2, true) = 'uid'
          AND pg_get_indexdef(i.indexrelid, 3, true) = 'session_id'
          AND pg_get_indexdef(i.indexrelid, 4, true) = 'result_revision'
          AND pg_get_indexdef(i.indexrelid, 5, true) = 'object_generation'
          AND pg_get_indexdef(i.indexrelid, 6, true) = 'received_at'
          AND pg_get_expr(i.indpred, i.indrelid) =
              '((state = ''complete''::text) AND (result IS NOT NULL) AND (object_uri IS NOT NULL) AND (staging_purge_at IS NULL) AND (NOT COALESCE((metadata ? ''phone_retry_blocked''::text), false)) AND ((audio_state IS NULL) OR (audio_state = ANY (ARRAY[''no_retained_text''::text, ''conflict''::text, ''row_sync_off''::text, ''unlisted_card''::text]))))'
    ) THEN
        RAISE EXCEPTION 'invalid session_audio_age_cover index';
    END IF;
END
$migration$;
