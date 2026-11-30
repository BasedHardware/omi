# 2026-11-29: a reconnect mid-speech no longer splits a v3 conversation

## What changed

The v3 builder keeps the open stretch open while a recording after one of its sources may still carry its
speech. Before, only a rotation-sealed recording (`v3_rotation_cap_seconds`) did this, rotation is off in prod,
and the hold applied only when that source spoke last. Contract:
[Recording-derived conversations v3](../../listen_pusher_pipeline.mdx#recording-derived-conversations-v3),
`CONVERSATIONS_V3_CAPTURE_CONTINUITY` (default `on`; `off` restores the old rule).

`database/conversations_v3.py` `_mark_successor_pending`:

- **Which sources.** Any loaded recording whose server seal came within 90 s of its last line
  (`policy.LIVE_SEAL_GAP`, either way within 10 s of skew). The seal is `record_sealed_at`, else
  `home_transcription_pending_at`; never `finished_at`, which is the last archived audio frame. A quiet seal
  comes at least 120 s after the last speech (`CONTINUE_GAP_SECONDS`), so it never qualifies and reads nothing.
  A source the user ended with Finish does not qualify either.
- **Which successor.** The next batch capture from the same `client_device_id` that opens within 90 s of that
  line. One query reads that time window (at most 32 metadata documents), so cards and other devices' rows in
  the window never hide it.
- **Which stretch.** The last stretch holding the source stays open whichever device spoke last
  (`outline.SUCCESSOR_HOLD`). Earlier stretches settle.
- **How long** (`policy.successor_hold_until`, absolute deadlines on server stamps).
  - While capturing: up to 15 min after it opened.
  - After a close inside that window: up to 15 min after the close, or 5 min (`FINISH_WAIT`) when the user
    ended it. Never past both windows.
  - A close after the capture window starts no wait. An expired hold stays expired through a late close, a
    reseal or a retry.
  - Failure receipts and future stamps never hold.
- **When it has landed.** Either the empty receipt (`record_transcription_empty`) proves the whole closed audio
  silent, or every unit of its latest seal was projected: `capture_end.seal_proof`, the capture ledger's
  `transcribed` transition. That takes one ledger read, only while the capture is partly projected. A first
  projected unit, silent or not, proves nothing. With no ledger document to check, the projection receipt
  decides, as before.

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
- **The user ends the capture:** the hold lasts at most 5 min after that Finish.
- **Reads while held:** the builder's existing follow-up wake runs a pass about once a minute. Each pass reads at
  most 32 metadata documents in the successor window (usually one or two), plus the capture's ledger document
  while it is partly projected.
