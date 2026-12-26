-- The place in the queue of a save that an operator asked for (audio_marks.sql). Claims go by it while it is set, so a
-- save that was claimed and not done comes back to its place, and the operator can tell its marks from what a
-- recording owes by itself. Nullable: an older worker neither reads nor writes it.
ALTER TABLE sessions ADD COLUMN audio_mark_at timestamptz;
-- Claims of that mark in a row that settled no piece. After a few of them it waits like everything else.
ALTER TABLE sessions ADD COLUMN audio_mark_tries integer;
