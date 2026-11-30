# 2026-11-30: an older stretch of late-landing speech settles on landing too

## What changed

`utils/conversations/v3/outline.py` `stretches` takes `settle_older`, which only the live builder pass sets
(`service.reconcile`, never derive or on-open). With `CONVERSATIONS_V3_SETTLE_ON_LANDING`, `_settle_older` leaves out
an older stretch (newer speech follows it) whose speech is older than the lock delay but landed less than the lock
delay ago, when no loaded recording's audio covers the silence gap after its last line (recorded silence proves it
ended), no conversation has placed any of its recordings yet (no claims) and none of them has lines in another
stretch. Manual-end and window-cap stretches are planned as before. Its recordings carry
`outline.SETTLE_UNTIL` (landing plus the lock delay): `preview_wakes` keeps them pending until then and
`_after_projection` wakes the owner at that instant (`omi_conversations_v3_settle_older_total`). Contract:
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

- **Old speech landing behind newer speech, with no recorded audio after it:** its card appears up to the lock delay
  (5 min) after its last file lands instead of at once, as the newest stretch already waits. A file landing in that
  window joins it. Production, same 24 h: 25,308 of 116,211 completed v3 cards were built from speech over 5 minutes
  old and finished within 4 minutes; in a 1,500-card sample, 71% had their own recorded silence after them and are
  unchanged, so at most about 7,200 cards a day (about 6%, half of them hidden from Home) wait.
- **Everything else:** unchanged. Live speech, the newest stretch, older stretches followed by recorded silence,
  placed stretches, backfill, re-derive and on-open passes keep their plan.
- **Reads and writes:** passes during the wait re-read the waiting recordings and rewrite their pending stamp; the
  stretch gets no outline call until it is planned. In the lab scenario the fix made 42 fewer reads, 13 fewer
  writes and 4 fewer outline calls than `origin/main`.
- **Rollback:** `CONVERSATIONS_V3_SETTLE_ON_LANDING=off` on the builder runners turns this off together with landing
  settlement for the newest stretch: at the default timing every stretch then counts from its last speech.
