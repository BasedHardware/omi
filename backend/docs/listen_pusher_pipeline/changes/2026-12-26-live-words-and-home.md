# Live words, lost replies and Home timing (26 December)

One pull request with separate changes. Each section is one of them.

## Long recordings keep every line, held recordings keep their audio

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
  A failure of the separate speech meter no longer prevents settlement of pending usage at close.
  Running out on macOS wakes the meter once. If the balance read fails, retries keep their normal minute interval.
- **Held audio.** Recovery erased a held recording even when its playback upload had failed. It now waits for the upload or
  keeps the held copy. See
  [Cap-held live audio and durable redrive](../entitlement-and-caps.md#cap-held-live-audio-and-durable-redrive).

No flag and no app release. Evidence: `tests/unit/test_live_day_long_words.py` (24 hours of invented speech),
`tests/unit/test_live_unsaved_batch.py`, `tests/unit/test_live_usage_intervals.py` and
`tests/unit/test_sync_cap_recovery_playback.py`.

## A lost reply no longer leaves a claim without a holder

A call can reach Redis or Firestore, be carried out, and lose its reply. The caller then read "failed" and every
later caller read "someone else holds it" until the claim timed out.

- **Finalization claim.** The job row carries `lease_claim_id`, unique to one claim call, in Python and Go. When the
  client resends the claim's commit, the transaction finds its own id and returns the same `lease_epoch`; the claim is
  counted once. Before, the job waited for its 25 minute lease. See
  [Conversation lifecycle](../conversation-lifecycle.md).
- **Run locks in Redis.** `database/redis_claims.py` (Go: `redisx.Claim`) writes a value unique to the call and, after
  an error, sends the same `SET NX` once more and compares. Key names and lifetimes are unchanged.
- **Summary stream.** `utils/conversations/v3/summary.py` writes the notes in a background task and the response only
  reads from it. A reader who leaves no longer drops the notes or keeps the writer lease. See
  [Conversations v3](../conversations-v3.md).
- **Naming a speaker.** A lost write race answers `save_failed` (retry), not `stale_speaker` (select again), and a
  speaker question answers 503, not 409, so the app keeps the card. See
  [Speakers](../speakers.md).
- **Journal recordings on the GPU route.** A pull that fails after its claim gives every reservation back with its
  attempt. If a journal check fails, the worker still gets the other recordings and only the affected reservation
  goes back. Only a recording whose stored fields cannot be read stays charged.

## Home rows for Go Batch uploads

Go Batch stores a conversation before it transcribes, and it keeps its quiet wait in Postgres. Three Home
readers assumed the row Python stores.

- A processing row's wait starts at the later of the capture end and `arrival_at`. A recording a phone kept
  offline for more than six hours no longer shows as failed while it is transcribed. Go keeps the first
  `arrival_at`.
- A first text for a trusted capture older than 72 hours is stored `processing_tier: historical`, as
  `historical_batch.stamp_batch` stores it: titled from the speech, with the summary offered on open.
- Legacy Home keeps Go's own row (`sync_batch_session_id` equal to its id) while it owes its first summary,
  for at most two hours after the capture end.

`backend/tests/unit/test_conversation_row_writers.py` checks every function that builds a conversation row.
No flag. Rollback is a revert of the change that carries this note.

## Home times a repeated notes pass from when it began

`begin_processing` stores `v3_process_started_at` in the patch that claims a pass. Home's wait
(`processing_anchor`, in Python and Go) starts at the latest of the capture end, `arrival_at` and that time, so
late speech or a retry on an old conversation no longer shows as failed at once.

- A claim that repeats on the same content keeps the first time. A stuck row still shows as failed after
  `HOME_PROCESSING_MAX_AGE_SECONDS`, also when each pass gives its attempt back.
- New content, a user's retry, or a claim after the row settled or failed gets a new time. Settling and failing
  clear the field. A parked backfill attempt restores the row, so it leaves no time behind.
- The field is not in the `Conversation` model, so merges, reprocessing and the wire never carry it.
- A row from an older server has no field, and its wait is unchanged until a new server claims it.
- Between the grouping pass that adds the speech and the claim, the old times still decide.

No flag. Rollback is a revert.

## Uploads that lost their audio or their retry

- A data-protection change (`migration_status`, or a `purging` privacy document) ends by itself, but uploads
  got the 409 that makes a phone park a file for good. `BatchPrivacyBlocked.passing` marks that state and the
  upload routes answer their usual retryable 503. A deletion, an unsupported protection level, a changed
  generation or cloud sync off still answers 409. The Go intake follows the same rule.
- Storage answering 401 or 403 while a batch unit's playback audio is saved is now retried within the existing
  24 hour bound. Before, the receipt closed at once and the staged copy was erased a day later.

No flags, indexes or backfills.

## Calendar matches at the start of a recording

Enrichment checks the meeting active at recording start against the finished conversation, using the same rules
as other calendar matches. If the match fails, overlap linking takes over. Listen stamps count as
`source="stamp"` and desktop Redis mappings as `source="mapped"`.
