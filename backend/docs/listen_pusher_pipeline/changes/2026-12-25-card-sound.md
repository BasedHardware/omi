# A conversation plays all the saved sound of its own time, once (2026-12-25)

One pendant often has two recordings of the same minutes: the live stream, and the phone's own copy that is uploaded
later. A conversation took its sound only from the recordings that own its words. That failed in two ways:

- **Missing.** The copy owned the words and had no saved sound, while the live recording had the sound and few words of
  its own. The conversation showed its text and played a few seconds. From 18 to 24 December this hid saved sound in
  about 12,000 conversations (2.6 %) of about 1,600 people.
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

**Deletion.** `store.release_claims` used to mark only the time a conversation claims on a recording as deleted. It now
also marks what the conversation plays there, so lent sound goes with the conversation. For a piece whose file was
replaced since, or that names no time, that is the time the conversation claims on any of its recordings. Time another
conversation claims stays, as before. A conversation shows no title and no line across a deletion on a recording it
names, so lent sound is not marked inside the whole time of another living conversation that claims part of the same
recording. The recording still holds that sound, and the neighbour can play it if it later gets live words around it,
as before. Only where the deleted conversation claims nothing on the recording but is known to play it, all of that
sound outside the claims of others is marked, also as before.
On a recording that another living conversation claims, a mark needs a start before its end: any other mark hides all
of that conversation. A claim on a single instant is marked a millisecond around it, cut where another claim starts or
ends. When claims touch the instant from both sides nothing is left, so the bare instant is marked and hides them:
without it the next line across that instant would show the deleted word. The builder drops a line of one instant also
at the edge of a mark (`outline._deleted`). A claim without a start or an end marks only time outside the living ones.
The deletion now reads those neighbours in its transaction, so it retries when a builder writes one at the same moment.

**Not covered.** Sound under a recording the conversation does not name; sound that was never saved; the clock of a
copy that runs seconds off the live one, which moves the lent sound by as much; a deletion on a recording that began
more than six hours before the moment and was not loaded.

**Rollout.** `CONVERSATIONS_V3_CARD_SOUND` (default on, kill switch). There is no backfill: a conversation changes the
next time a pass plans it. `off` stops lending and playing once. The next pass then keeps the sound already lent, still
returns a moment that belongs to something else by now, and plays the moments cut as doubled again.

**Metric.** `omi_fallback_total{component="conversations_v3",from="card_sound"}` counts `malformed` for each
conversation whose stored audio list could not be read, and `unavailable` for each pass whose read of nearby recordings
failed. Such a conversation may miss sound until the next pass plans it; nothing schedules that pass.
