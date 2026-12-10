# 2026-12-10: a transient batch playback store failure no longer completes a receipt without audio

**Problem.** For a receipt with `audio_required`, `Projector.persist_playback` stores the retained chunk through
the legacy `utils/sync/merge_audio.store_intake_audio`. That store caught every exception and logged
`sync: failed to store …`. This included GCS 5xx and timeouts left after the client's retries, and a write fence
whose Firestore read failed. `persist_sync_playback` then listed no chunks and returned `no_chunks` without
leaving debt, and the receipt went to `ready`. Staging expiry was then scheduled at completion, so the
conversation had no player and nothing could repair it. A transient error in the staging fetch on the same step
already propagated and was retried.

**Change.**

1. `persist_playback` passes `retry_on=projection_exception_transient` (the projection's existing classifier).
   A store failure retries when it or the infrastructure error it wraps (`__cause__`) is transient. The receipt
   stays `persisted`, and the existing finish and outbox retry runs the step again on the same generation-pinned
   staging input. Any other failure keeps the old warning and closes the step. The legacy sync caller passes no
   `retry_on` and stays best-effort.
2. With `retry_on`, `upload_audio_chunk(strict=True)` treats different bytes already committed under the stable
   chunk key as a confirmed conflict. It raises `StoredChunkConflict`, a non-transient error, so the step closes
   and the committed object is not overwritten. A failed verification read propagates so it is retried. Legacy
   callers keep update-in-place.
3. The async follow-up (`ProjectionFollowups.finish_part`) bounds a failed playback step with the sync walk's
   poison-head predicates. A transient failure stamps `projection_blocked_since` once per episode and retries.
   A non-transient failure, or one past the existing 24 h head bound (`head_retry_bound_exceeded`), closes the
   playback attempt (`event=batch_projection_followup action=playback outcome=closed`) so the committed receipt
   can finish. No disposition is written.

**Consequence.** While a store or fence failure lasts, the conversation's enrichment and `ready` wait for it, for
at most the 24 h bound on the async path. The normal path adds no reads, writes or CPU.

**Not covered.** Rows already completed without chunks, and conversations with no batch receipt (legacy sync,
redirects and other ownership paths), are outside this change.
