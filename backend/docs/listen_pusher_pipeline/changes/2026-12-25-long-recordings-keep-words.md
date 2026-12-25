# Long recordings keep every line, held recordings keep their audio

- **Live words.** Firestore reports a full transcript in several wordings, and the live save loop knew only one. The others
  were retried on the same full row until the session ended. One classifier now owns all of them, and a full row is
  replaced on the first refusal without dropping lines. See [live listen](../live-listen.md).
- **Later rows.** The recording's live pointer moves with each replacement, so a day-long recording can fill several rows.
  Each displaced row is finalized.
- **Shutdown.** The save loop pauses between final attempts instead of spinning on the event loop.
- **Failed saves.** The batch being saved is kept apart until the store confirms it, so a retry never pushes out newer
  words. A failed read of the conversation or a missing row no longer ends the recording or drops the batch.
- **Live usage.** Each interval has its own key and hour and is counted once, whether its write failed or only its reply was
  lost. This adds one expiring marker document per flush. A balance that cannot be refreshed is counted down locally.
- **Held audio.** Recovery erased a held recording even when its playback upload had failed. It now waits for the upload or
  keeps the held copy. See
  [Cap-held live audio and durable redrive](../entitlement-and-caps.md#cap-held-live-audio-and-durable-redrive).

No flag and no app release. Evidence: `tests/unit/test_live_day_long_words.py` (24 hours of invented speech),
`tests/unit/test_live_unsaved_batch.py`, `tests/unit/test_live_usage_intervals.py` and
`tests/unit/test_sync_cap_recovery_playback.py`.
