# 2026-11-30: an older stretch of late-landing speech settles on landing too

## What changed

`utils/conversations/v3/outline.py` `stretches` takes `settle_older`, which only the live builder pass sets
(`service.reconcile`, never derive or on-open). With `CONVERSATIONS_V3_SETTLE_ON_LANDING`, `_settle_older` leaves out
an older stretch (newer speech follows it, or it already holds a stored deadline) when all of these hold:

- its speech is older than the lock delay, but it landed less than the lock delay ago;
- no transcribed audio covers the silence gap after its last line (`_audio_covers`: completed, projected or
  transcribed recordings only, on capture-time ends, never an arrival-stamped `finished_at`);
- no conversation has placed any of its recordings (no claims), and none of them has lines in another stretch;
- it is not bounded by a manual end or the window cap.

Its recordings stay pending until the lock delay after its last landing. The commit stores that deadline on each
recording as `v3_settle_until` and clears it once the stretch is planned, so the wait holds after the newer
conversation locks and leaves the loaded page. `_after_projection` enqueues a `settlement_deadline` Cloud Task at the
deadline (`triggers.enqueue(settlement=True)`, its own per-second task name); the task route answers 503 while the
builder lease is busy, so the queue retries it.

When the pending page is full, `database/conversations_v3.load` also reads the pending siblings of a held source by
capture time (`_load_held_pending_siblings`, on the existing `conversations_v3_pending_capture_continuation` index),
because the page is ordered by `v3_pending_since`, not capture time. A sibling it cannot load marks the stretch, which
then waits up to `policy.TRANSCRIPT_WAIT` past its deadline, re-checked once a minute.
`omi_conversations_v3_settle_older_total` counts passes that hold an older stretch, and `backend-sync`'s managed
Prometheus keeps it. Contract:
[Recording-derived conversations v3](../../listen_pusher_pipeline.mdx#recording-derived-conversations-v3).

## Why

Only the newest stretch may stay open, so `stretches` finished every older stretch at once, however recently its
speech landed. Settling on landing, which exists so that "an offline batch whose speech is already old must not lock
the moment it arrives", therefore protected only the newest stretch. Device sync uploads an older talk file by file,
often after newer speech has landed: each file's stretch finished on arrival, and the next file of the same talk,
landing a minute later, could not move the published boundary (`planner.preserve_finished_windows`) and became a card
of its own. Late-speech absorption (`CONVERSATIONS_V3_ABSORB_LATE_SPEECH`, #26769) joins an earlier file to a later
published card, backward only; a later file after a published card still became its own card, and the reverse order
cost a published partial card and a notes rewrite.

Production, 24 h to 2026-11-30 04:22 UTC, metadata only: 110 adjacent v3 card pairs with no gap, disjoint
recordings, no manual cut and 50+ words each side. 53 involve a recording that arrived through device sync; in 21 of
those the first card was built already finished while newer speech from the same device existed, and its
neighbour landed within 5 minutes. In 19 of the 21 none of the first card's recordings had been placed before, the
case this change waits for.

## Latency and cost

- **Old speech landing behind newer speech, with no transcribed audio after it:** its card appears up to the lock
  delay (5 min) after its last file lands instead of at once, as the newest stretch already waits. A file landing in
  that window joins it. Production, same 24 h: 25,407 of about 116,000 completed v3 cards were built from speech over
  5 minutes old and finished within 4 minutes; in a 1,500-card sample, 70% had transcribed audio covering the next
  5 minutes and are unchanged, so at most about 7,600 cards a day (about 6.5%, half of them hidden from Home) wait.
- **A pending sibling the loader could not load:** only when the pending page is full; the stretch waits up to
  15 minutes past its deadline.
- **Everything else:** unchanged. Live speech, the newest stretch, older stretches followed by transcribed audio,
  placed stretches, backfill, re-derive and on-open passes keep their plan.
- **Reads and writes:** the sibling query runs only on a full pending page, one query per held cluster, bounded by
  the page size plus 33 documents. Each wait writes the deadline once (again when a new landing moves it) and gets no
  outline call until the stretch is planned.
- **Rollback:** `CONVERSATIONS_V3_SETTLE_ON_LANDING=off` on the builder runners turns this off together with landing
  settlement for the newest stretch: at the default timing every stretch then counts from its last speech.
