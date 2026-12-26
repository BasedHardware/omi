# A conversation plays all the saved sound of its own time, once (2026-12-25)

One pendant often has two recordings of the same minutes: the live stream, and the phone's own copy that is uploaded
later. A conversation took its sound only from the recordings that own its words. That failed in two ways:

- **Missing.** The copy owned the words and had no saved sound, while the live recording had the sound and few words of
  its own. The conversation showed its text and played a few seconds. This hid saved sound in part of the
  conversations.
- **Doubled.** When both recordings owned words and both had sound, the builder joined both, so the same minutes
  played twice.

`utils/conversations/v3/card_sound.py` now runs on the planned rows of each pass, after `planner.build`:

- **Lend.** Where a conversation owns words of a device and plays nothing, it plays another recording of that device
  that it already names. A moment is never lent when, on any recording of that device, it belongs to another
  conversation, to words nobody has placed yet or to a deleted conversation. A pass does not load a recording whose
  only conversation was deleted, so before it lends it reads the claims and deletions of the recordings of that time
  (`database/conversations_v3_nearby.py`: one query per conversation that borrows, at most 301 rows, no transcript, one
  attempt of 5 seconds). When that read fails or finds too many rows, the conversation is lent only what it already
  played before the pass, and that plan does not ask again (a pass can plan a few times). A deletion that names no
  time counts for the whole time of its recording.
  Nothing is lent while a named recording is not loaded, or from sound with an untrusted clock, another lock state or
  another protection level.
- **Return.** Lent sound is not owned. When late words or another recording give the moment to another conversation,
  the borrower stops playing it in the same pass and the new owner plays it.
- **Once.** A moment that two recordings of one device cover plays from the phone's copy; the live recording fills what
  the copy lost. Overlaps under one second stay.
- **Order.** Pieces play in recorded time, not file by file (`v3/audio.py`, `backend-go/internal/playback`).

Only sound changes: claims, words, notes, summaries, minutes and transcription are untouched.

**Deletion.** A delete used to mark only the time a conversation claims on a recording. `database/recording_cuts.py` now
also marks what the conversation plays there, so lent sound goes with the conversation. For a piece whose file was
replaced since, or that names no time, that is the time the conversation claims on any of its recordings. Time another
conversation claims stays, as before. A conversation shows no title and no line across a deletion on a recording it
names, and gets no notes when the deletion reaches one of its lines, so lent sound is not marked inside the whole time
of another living conversation that claims part of the same recording. The recording still holds that sound, and the
neighbour can play it if it later gets live words around it, as before. Only where the deleted conversation claims
nothing on the recording but is known to play it, all of that sound outside the claims of others is marked, also as
before. On a recording that another living conversation claims, a mark needs a start before its end: any other mark
hides all of that conversation. A claim on a single instant is marked a millisecond around it, cut where another claim
starts or ends. When claims touch the instant from both sides nothing is left, so the bare instant is marked and hides
them: without it the next line across that instant would show the deleted word. The builder drops a line of one instant
also at the edge of a mark (`outline._deleted`). A claim without a start or an end marks only time outside the living
ones, and on a recording nobody else claims, the whole time of the deleted conversation.

How this fits [one commit per delete](2026-12-24-card-delete-one-commit.md):

- **A neighbour that changes during the delete.** The cut reads the times of the neighbours in the delete's transaction,
  and still reads recordings without a lock. A neighbour cannot grow into a mark before the mark commits. A builder that
  planned such growth then finds the recording changed and plans again. A new claim on the recording makes the delete
  start over, as before. Only a write to the neighbour itself can wait for a delete, and live speech never writes one.
- **What it reads.** Also `started_at` and `audio_files` of the recording, and `started_at`, `finished_at` and `deleted`
  of a neighbour, never a transcript. Neighbours are read only where the deleted conversation plays or may have played.
- **A delete that waits** (`send_blocked_spans`) keeps the same interval from vendors, played sound included. The cut
  works the interval out again: a moment that a living conversation took meanwhile is not cut, and its block is lifted in
  the same commit. Until then vendors do not get that moment. A block hides nothing, so it reads neighbours without a
  lock.
- **Unchanged:** a full recording, a repeated delete, a merge that moves claims, and the audio purge, which depends on
  claims only.

**Not covered.** Sound under a recording the conversation does not name; sound that was never saved; the clock of a
copy that runs seconds off the live one, which moves the lent sound by as much; a deletion on a recording that began
more than six hours before the moment and was not loaded.

**Rollout.** `CONVERSATIONS_V3_CARD_SOUND` (default on, kill switch). There is no backfill: a conversation changes the
next time a pass plans it. `off` stops lending and playing once. The next pass then keeps the sound already lent, still
returns a moment that belongs to something else by now, and plays the moments cut as doubled again.

**Metric.** `omi_fallback_total{component="conversations_v3",from="card_sound"}` counts `malformed` for each
conversation whose stored audio list could not be read, and `unavailable` for each pass whose read of nearby recordings
failed. Such a conversation may miss sound until the next pass plans it; nothing schedules that pass.
