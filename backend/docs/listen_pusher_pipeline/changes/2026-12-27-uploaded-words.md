# Conversations made from uploaded words

A conversation created by `from-segments` holds words that the client transcribed. It stores its account's cloud sync
setting, so batch transcription took it for a recording and waited for audio.

- **Reservation (#31228):** `record_capture_eligible` refuses a conversation made from uploaded words
  (`made_from_uploaded_words`: a client session ID, or capture evidence with the origin `from_segments`). A short one is
  no longer held back from lists by that reservation, which lasted up to two hours. Conversations reserved earlier keep
  their reservation.
- **Later audio:** such a conversation keeps its words when a silent recording lands in it, as in Go. A recording with
  speech works as before.

There is no flag, setting or backfill. Tests: `test_only_a_recording_is_reserved_for_batch` and
`test_a_silent_recording_keeps_uploaded_words` in `test_batch_pipeline_live_firestore.py`.
