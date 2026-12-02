# 2026-11-30: an older stretch of late-landing speech settles on landing too

> **Superseded in part (2026-12-01, #26998).** The 32-document and 10-second ceiling below still holds for main's
> sibling lookups and for every owner off the settle-older allowlist. For an allowlisted owner the widened lookup of the
> ten-minute window has a scope of its own (16 documents and 3 seconds a pass), so a pass reads at most 32 documents
> through an ordinary load ladder, at most 48 on a commit-time batch-cap re-entry, and spends at most 13 seconds on
> lookups. See `2026-12-01-v3-older-sync-window-ten-minutes.md` and the pipeline contract.

## What changed

Everything below runs only for owners `config.conversations_v3.settle_older_enabled` admits: on
`CONVERSATIONS_V3_SETTLE_OLDER_OWNERS` (owner tags `sha256(uid)[:12]` or `*`, read per pass), with the live builder
settling on landing and `CONVERSATIONS_V3_SETTLE_ON_LANDING` not `off` (at any timing, custom timing included). The default
is empty: no hold, no sibling lookup, no settlement wake is dispatched, the task route refuses a `settlement_deadline`
payload with main's own 422, `has_pending` and the projection commit run main's code, and `/metrics` has no
`omi_conversations_v3_settle_older_total` series (registered on its first use). Every pass is main's. It ships dark
and is enabled for a test allowlist first.

`utils/conversations/v3/outline.py` `stretches` takes `settle_older`, which only the live builder pass sets
(`service.reconcile`, never derive or on-open). With `CONVERSATIONS_V3_SETTLE_ON_LANDING`, `_settle_older` leaves out
an older stretch when all of these hold:

- every recording in it is a device-sync landing (`outline.device_sync_landing`: sync intake stamped its content
  revision, a positive integer; no other sync stamp counts; and it is not a live capture sync extended,
  `sync_live_target`), all from one known device;
- a newer stretch holds speech from that same device, or the stretch already stores a deadline;
- its speech is older than the lock delay, but it landed less than the lock delay ago;
- no transcribed audio covers the silence gap after its last line (`_audio_covers`: completed, projected or
  transcribed recordings only, on capture-time ends, never an arrival-stamped `finished_at`);
- no conversation has placed any of its recordings (no claims), and none of them has lines in another stretch;
- it is not bounded by a manual end or the window cap.

Live, batch and rotation captures, and synced speech behind only another device's speech, keep their schedule.
The held recordings stay pending until the lock delay after the stretch's last landing. The commit stores that
deadline on each recording as `v3_settle_until` and clears it once the stretch is planned, so the wait holds after
the newer conversation locks and leaves the loaded page. The deadline counts from the latest valid landing of the
stretch's own sources: an out-of-range stamp is dropped before the maximum, so it cannot hide a valid landing. `_after_projection` enqueues a `settlement_deadline` Cloud
Task at every distinct deadline it holds (`triggers.enqueue(settlement=True)`, its own per-second task name), so a held
row keeps its wake whichever page later loads it, and one a minute past a deadline while a sibling is missing; the
task route answers 503 while the builder lease is busy, so the queue retries it. A source held past its deadline is
looked at again 30 s later (`preview_wakes` rotates that deadline on its own, before it meets the source's Finish or
preview wake, so an earlier Finish deadline never moves). Each wake is retried briefly; one
that still cannot be created makes the pass report more work. `service.has_pending` also re-creates the wake of the
earliest held source off the page (idempotent by name) and reports more work until that succeeds, so a hold never
ends up with neither a wake nor a continuation.
`service.has_pending` reads pending work in `v3_pending_since` order and does not count a recording held until a
future settlement deadline, so held recordings on other pages do not keep the pass chain going.

When the pending page is full and settling on landing is on, `database/conversations_v3.load` also looks for the
off-page pending siblings of a held device-sync file (`_hold_for_pending_siblings`): pending captures that start
within 20 minutes of its capture span, on the existing `conversations_v3_pending_capture_continuation` index. It
reads capture metadata only: it never decodes a sibling or adds it to the pass, so a sibling can trigger no
transcript read and no neighbour reads. Only one of that device's captures found within the silence gap of its
capture span marks the stretch, which then waits until both share a page, up to `policy.TRANSCRIPT_WAIT` past its
deadline; a lookup that cannot finish or fails marks nothing, so the stretch keeps main's plan. One pass reads at most 32 documents for every held cluster across all
its load attempts (`SiblingReads`, shared by the bounded-load ladder and its batch-cap retry). Each RunQuery's whole
limit is taken from that allowance before it is sent, and it is never resumed (`FIRESTORE_NO_RETRY`: the SDK's resume
after a mid-stream error would ask for the same limit again), so no call returns more than was charged; a finished
call gives back what it did not return. Any failure, a read or a capture field it cannot parse, ends the lookup for
the rest of the pass, every later load attempt included (`SiblingReads.failed`), is logged and counted as a degraded
fallback, and the pass goes on with main's plan.

Every stored field this path reads is read best effort (`outline.instant`): a value that is not a valid instant in
2000–2100 or a valid duration counts as absent, and every clock sum on the path (skew, lock delay, transcript wait,
deadlines, coverage, lookup windows) goes through `outline.shifted`, which gives no result when the sum overflows or
leaves that range. Only an eligible stretch's clocks are read, and a stretch whose clocks cannot be placed keeps
main's plan. Unreadable coverage is no coverage, an unreadable stored deadline is no hold, and in `has_pending` an
unreadable stamp is owed work, as on main; none of them fails the pass. A sibling is evidence only with the same
known device and a gap strictly below the silence gap (as grouping joins speech). Each lookup query has a 3 s timeout
and a pass's lookups share 10 s (`SIBLING_SECONDS`), far inside the 240 s builder lease; past either, the stretch keeps
main's plan. `has_pending` answers owed work as soon as it reads it, so a later failure of the same read cannot lose
it, and its narrowing read has a 3 s timeout. `omi_conversations_v3_settle_older_total` counts passes that
hold an older stretch, and `backend-sync`'s managed Prometheus keeps it. Contract:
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

- **A device's synced old speech landing behind that device's newer speech, with no transcribed audio after it:**
  its card appears up to the lock delay (5 min) after its last file lands instead of at once, as the newest stretch
  already waits. A file landing in that window joins it. Production, same 24 h: 25,408 of about 116,000 completed v3
  cards were built from speech over 5 minutes old and finished within 4 minutes. In a 1,500-card sample, 442 had no
  transcribed audio covering the next 5 minutes; 213 of those were device-sync files from one device, and 186 had
  newer speech from that device before the card was built. So about 3,150 cards a day (about 2.7%, two thirds of
  them hidden from Home) wait.
- **A pending sibling off the page:** only when the pending page is full; the stretch waits until both share a page,
  up to 15 minutes past its deadline, re-checked once a minute.
- **Everything else:** unchanged. Live, batch and rotation captures, synced speech behind only another device's
  speech, the newest stretch, older stretches followed by transcribed audio, placed stretches, backfill, re-derive
  and on-open passes keep their plan.
- **Reads and writes:** the sibling lookup runs only on a full pending page with settling on landing on, for held
  device-sync files, at most 32 metadata documents per pass, and reads no transcript. `has_pending` reads a second page (in pending order) only when
  every other pending source it found is held until a future deadline. Each wait writes the deadline once (again when
  a new landing moves it) and gets no outline call until the stretch is planned.
- **Rollback:** `CONVERSATIONS_V3_SETTLE_ON_LANDING=off` on the builder runners turns this off together with landing
  settlement for the newest stretch: at the default timing every stretch then counts from its last speech, and the
  sibling read does not run.
