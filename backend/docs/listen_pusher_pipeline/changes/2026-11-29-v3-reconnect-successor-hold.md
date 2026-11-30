# 2026-11-29: a reconnect mid-speech no longer splits a v3 conversation

## What changed

The v3 builder keeps the open stretch open while a recording after one of its sources may still carry its
speech. Before, only a rotation-sealed recording (`v3_rotation_cap_seconds`) did this, rotation is off in prod,
and the hold applied only when that source spoke last. Contract:
[Recording-derived conversations v3](../../listen_pusher_pipeline.mdx#recording-derived-conversations-v3),
`CONVERSATIONS_V3_CAPTURE_CONTINUITY` (default `on`; `off` restores the old rule).

`database/conversations_v3.py` `_mark_successor_pending`:

- **Which sources.** Any loaded recording whose latest server seal came within 90 s of its last line
  (`policy.LIVE_SEAL_GAP`, either way within 10 s of skew). The seal is `record_sealed_at`, else
  `home_transcription_pending_at`; never `finished_at`, which is the last archived audio frame. A quiet seal
  comes at least 120 s after the last speech (`CONTINUE_GAP_SECONDS`), so it never qualifies and reads nothing.
  A source the user ended with Finish does not qualify either.
- **Which successor.** The next batch capture from the same `client_device_id` that opens within 90 s of that
  line.
  - Each such seal gets its own lookup of that window, most recent seal first, read in pages of 16.
  - All the lookups of one pass read at most 64 documents (an empty query counts as one), so cards and other
    devices' rows cannot hide a successor, and one crowded window cannot starve another.
  - The first successor the user ended (a requested or applied Finish) fences off every later capture, even
    once it is discarded with its Finish kept. Any other discarded successor never holds.
- **Rotation keeps main's lookup and hold.** A successor still capturing within the cap, or processing within
  15 min of `finished_at`, marks a page continuation, exactly as before. Only where main lets go does a successor
  that closed inside the cap window still wait for its transcript, on the trusted stamps below.
- **Which stretch.** The last stretch holding the source stays open whichever device spoke last
  (`outline.SUCCESSOR_HOLD`). Earlier stretches settle.
- **How long** (`policy.successor_hold_until`, absolute deadlines on server stamps that do not move).
  - While capturing: up to 15 min after `created_at`.
  - After a first close inside that window: up to 15 min after it, never past both windows. The first close is
    the earliest of `record_admitted_at`, `home_transcription_pending_at` and `record_sealed_at`, so a reseal
    cannot restart the wait.
  - A close after the capture window starts no wait. An expired hold stays expired through a late close, a
    reseal or a retry.
  - A Finish bounds every wait to 5 min (`FINISH_WAIT`) after the trusted request time
    (`v3_finish_requested.at`). Without that stamp, the bound runs from the first close.
  - Failure receipts and future stamps never hold.
- **When it has landed.** Any one of three things ends the wait.
  - The empty receipt (`record_transcription_empty`) proves the whole closed audio silent.
  - The durable proof that every unit of the latest seal landed (`capture_end.units_landed`). Projection writes it
    in the transaction that commits the authoritative sibling completion. This is the change to
    `database/batch_pipeline_projection.py`: `record_units_landed_seal_at`, the seal the job covered, written
    only while the row still carries that seal.
  - For seals completed before that proof existed, the capture ledger's best-effort `transcribed` transition
    after the latest seal (`capture_end.seal_proof`). It takes one read with a 3 s timeout and no retry, once per
    successor per pass.
  - A first projected unit proves nothing, silent or not, nor does a unit held for recovery (`units_held`).
    Without any proof the wait runs to its bound.

## Why

A phone's socket dropped mid-call and reconnected two seconds later. Listen sealed the first recording and
opened a second one at once. The first recording's speech landed right away. The second recording had no
transcript until it sealed ten minutes later. The builder read that as silence, locked the first card five
minutes after its speech landed, and the second recording's speech became a second card.

A one-day metadata scan of prod v3 cards found about 1,000 cuts with no gap that fall exactly at a recording
boundary, about 110 of them between two cards of 50+ words. That is an upper bound: a topic cut can also land on a
boundary. The pipeline lab scenario `reconnect_successor_lands_late` replays the shape. It fails on the previous
main and passes here.

## Latency and cost

- **Quiet seals** (how a conversation normally ends): no change, and no extra read.
- **Reconnect mid-speech, then the talk goes on:** one card. It locks on the normal lock delay after the rest of
  the capture lands.
- **Reconnect mid-speech, then silence:** the card comes up to about 10 min later than today. A silent batch
  capture stays in progress while the socket streams (`utils/stt/speech_clock.quiet_since`).
- **Worst case, about 30 min after the reconnect:** the capture runs almost 15 min, closes, and its transcript
  never lands.
- **A capture running past 15 min after a reconnect:** still splits, up to 10 min later than before.
- **The user ends the capture:** the hold lasts at most 5 min after the Finish request, however late the close.
- **A capture whose proof never comes** (a projection completed before this deploy, with no ledger
  `transcribed`): it waits out its bound, 15 min after its first close.
- **Reads while held:** the builder's existing follow-up wake runs a pass about once a minute. Each pass reads at
  most 64 metadata documents in the successor windows (usually one or two), plus, without the durable proof, one
  ledger document per partly projected successor.
