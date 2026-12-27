-- A second index for an installation with many pieces, beside session_audio_age of migration 026 and under its own name.
-- With it the first claim of a process reads this index alone and not the pieces themselves; without it claims work the
-- same, only slower. It needs the columns of sessionprivacy's migrations.
CREATE INDEX CONCURRENTLY session_audio_age_wide ON session_chunks
    ((CASE WHEN object_generation>1000000000000000 THEN to_timestamp(object_generation/1000000.0) ELSE received_at END))
    INCLUDE (uid, session_id, object_generation, received_at)
    WHERE state='complete' AND result IS NOT NULL AND object_uri IS NOT NULL AND staging_purge_at IS NULL
      AND NOT COALESCE(metadata ? 'phone_retry_blocked', false)
      AND (audio_state IS NULL OR audio_state IN ('no_retained_text','conflict','row_sync_off','unlisted_card'));
