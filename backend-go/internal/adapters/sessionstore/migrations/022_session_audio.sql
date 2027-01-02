-- SCA-7612: a session owes a save of its playable audio until audio_retry_at is
-- cleared, and is asked again when that time passes. audio_state is what the last
-- save did with one piece; NULL is a piece no save has settled. Both are nullable:
-- an older worker neither reads nor writes them.
ALTER TABLE sessions ADD COLUMN audio_retry_at timestamptz;
ALTER TABLE session_chunks ADD COLUMN audio_state text;
