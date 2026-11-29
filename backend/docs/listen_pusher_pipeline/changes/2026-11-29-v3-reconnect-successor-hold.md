# 2026-11-29: a reconnect mid-speech no longer splits a v3 conversation

## What changed

The v3 builder keeps a stretch open while the next recording may still carry its speech, after a seal that
cut live speech. Until now only a rotation-sealed recording (`v3_rotation_cap_seconds`) did this, and rotation
is off in prod. Contract: [Recording-derived conversations v3](../../listen_pusher_pipeline.mdx#recording-derived-conversations-v3),
`CONVERSATIONS_V3_CAPTURE_CONTINUITY` (default `on`; `off` restores the old rule).

`database/conversations_v3.py` `_mark_successor_pending` now also holds when all of these are true:

- the latest spoken recording sealed within `policy.LIVE_SEAL_GAP` (90 s) of its last line;
- the next recording from the same `client_device_id`, a batch capture, opened within 90 s of that line;
- that capture is still in flight: `in_progress` for at most `policy.TRANSCRIPT_WAIT` (15 min) after it opened,
  or sealed without its batch projection receipt (`record_projection_revision`, failure receipts end the wait)
  for at most 15 min after `finished_at`.

A quiet seal comes at least `CONTINUE_GAP_SECONDS` (120 s, the shortest listen timeout) after the last speech,
so the recording listen opens right after it never holds, and the loader skips the successor read entirely.
`policy.awaiting_transcript` now also treats a batch capture that closed before its transcript landed as
pending. That state was a gap for rotation successors too: the builder re-runs every minute while a stretch
is held, so the hold could drop in the minute between capture close and transcript landing.

## Why

A phone's socket dropped mid-call and reconnected two seconds later. Listen sealed the first recording and
opened a second one at the same instant. The first recording's speech landed at once; the second recording
had no transcript until it sealed ten minutes later. The builder read that as silence, locked the first card
five minutes after its speech landed, and the second recording's speech became a second card. A one-day
metadata scan of prod v3 cards found about 1,000 cuts with no gap that fall exactly at a recording boundary, about
110 of them between two cards of 50+ words: an upper bound, since a topic cut can also land on a boundary.

## Latency and cost

- Quiet seals (how a conversation normally ends): no change, and no extra read.
- Reconnect mid-speech, then the talk goes on: one card. It locks on the normal lock delay after the second
  recording's transcript lands.
- Reconnect mid-speech, then silence: a silent batch capture stays in progress while the socket streams
  (`utils/stt/speech_clock.quiet_since`), so the card waits until 15 min after the reconnect instead of 5 min
  after its speech landed: up to about 10 min later.
- Worst case: the capture runs almost 15 min, seals, and its transcript never lands. The card waits about
  30 min after the reconnect.
- A capture that runs longer than 15 min after a reconnect still splits, up to 10 min later than before.
- While a stretch is held, the builder's existing follow-up wake runs a pass about once a minute. Each pass
  adds one successor read of at most 8 metadata-only documents.
