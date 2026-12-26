-- Why the save of a recording waits, on the session and on every piece it waits for: unplaced or cards_unread.
-- Only a piece with a reason on both may have its staged copy renewed (audio_wait.go), so no setting can widen that.
-- The count is of one UTC day, for the daily limit. Nullable: an older worker neither reads nor writes them.
ALTER TABLE sessions ADD COLUMN audio_wait text;
ALTER TABLE sessions ADD COLUMN audio_renewed_on date;
ALTER TABLE sessions ADD COLUMN audio_renewed integer;
ALTER TABLE session_chunks ADD COLUMN audio_wait text;
