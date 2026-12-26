-- The sessions that owe a save of their playable audio, for ClaimAudio, OverdueAudio and OwedAudio in audio.go.
-- The publication time is in the key so that a claim for the last day skips older owed sessions without reading them.
--
-- An operator creates it by hand: "Index for the sessions that owe a save" in backend/docs/runbooks/batch-runtime-ramp.md.
-- It is not in migrations/ on purpose. CONCURRENTLY cannot run in the migration's transaction, and a pending file there
-- that is not additive stops every workerd install. workerd works with and without this index.
CREATE INDEX CONCURRENTLY session_audio_owed ON sessions (audio_retry_at, (COALESCE(last_result_at, last_chunk_at)))
    WHERE audio_retry_at IS NOT NULL AND deleted_at IS NULL;
