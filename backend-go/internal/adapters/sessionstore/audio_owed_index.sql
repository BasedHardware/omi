-- The sessions that owe a save of their playable audio, for ClaimAudio, OverdueAudio and OwedAudio in audio.go.
-- The first key is the order of claims: audioClaimOrder in audio.go, word for word, or no claim uses the index. If one
-- changes, change both and create the index again. The other two keys are the publication time and the end of the lease.
-- With them a claim skips older sessions, and sessions that somebody is saving now, without reading their rows.
--
-- An operator creates it by hand: "Index for the sessions that owe a save" in backend/docs/runbooks/batch-runtime-ramp.md.
-- It is not in migrations/ on purpose. CONCURRENTLY cannot run in the migration's transaction, and a pending file there
-- that is not additive stops every workerd install. workerd works with and without this index.
CREATE INDEX CONCURRENTLY session_audio_owed ON sessions (
    (CASE WHEN audio_mark_tries>=8 THEN audio_retry_at ELSE COALESCE(audio_mark_at,audio_retry_at) END),
    (COALESCE(last_result_at,last_chunk_at)),
    audio_retry_at
) WHERE audio_retry_at IS NOT NULL AND deleted_at IS NULL;
