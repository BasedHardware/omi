# 2026-12-10: the phone's upload copy of a live capture no longer becomes its own conversations

## What changed

The v3 builder leaves an upload copy of a live batch capture out of grouping until that capture's transcript
lands, bounded. Contract:
[Recording-derived conversations v3](../../listen_pusher_pipeline.mdx#recording-derived-conversations-v3),
`CONVERSATIONS_V3_UPLOAD_COPY_HOLD` (default `on`; `off` restores grouping the copy as soon as it lands).

- **Which copy** (`utils/conversations/v3/copy_hold.py` `target_id`). An upload recording with no claims yet,
  not a batch capture itself and not `sync_live_target`, whose `sync_bridge_pending.target_id` names another
  recording, from a known `client_device_id`.
- **Which capture** (`until`). The bridge target is a `batch_live_v1` recording from the same device, not
  deleted, discarded, merged or private, opened no later than the copy's start (60 s of skew allowed).
- **How long.** The successor-hold deadlines from #26749 (`policy.successor_hold_until`), absolute and on server
  stamps, with a 2 hour capture window because rotation is off in prod and a capture can last a meeting:
  - While the capture records: up to 2 h after it opened.
  - After its first close: up to 15 min after it (never past the window plus 15 min).
  - A Finish bounds the wait to 5 min after the request. A failure receipt ends it at once.
  - Landed (`policy.awaiting_batch_transcript` false) ends it at once.
- **What waiting means.** The loader marks the copy (`outline.COPY_HOLD`); `outline.stretches` leaves it out;
  the commit keeps it pending (`preview_wakes`), and the pass schedules a `self_hold` wake at the mark. While
  the capture records, the mark is the next 5-minute step from the capture's open (`look_again`), so passes stay
  on one chain of minute slots. In prod a capture's close already wakes the builder (`recording_short_path`).
- **Then** the copy groups as before. When the capture's transcript landed, the copy joins its conversation and
  the existing same-stretch dedupe (`receipt_copy`, `sync_repeats`) drops or hides its repeated lines. When it
  never landed, the copy's speech shows on its own 15 minutes after the capture closed.

## Why

Issue #27916: one meeting became several overlapping conversations. The phone uploads a copy of audio the live
socket already delivered into a batch-lane recording. The copy's pieces land and lock within minutes, each as
its own card, while the live capture is still recording and has no transcript yet; when it lands it can only
join one of them. On 2026-12-09, 474 accounts had overlapping live and upload conversations from one device
(1,373 such pairs; 89% of the recording pairs on iOS).

The pipeline lab scenario `upload_copy_waits_for_live_transcript` replays the shape (a 52 minute capture, the
copy in four pieces from minute 10). It fails on main (four overlapping conversations) and passes here (one).
`upload_copy_live_transcript_lost` covers the bound.

## Latency and cost

- **Copy with a live capture that lands:** one conversation; the copy's speech is not on Home until the capture
  lands (it was a duplicate).
- **Live transcript lost:** the copy shows 15 minutes after the capture closes (5 after a Finish), at most 2 h
  15 min after the capture opened.
- **Reads:** at most one field-masked read of the capture per pass while a copy is held (8 per pass at most), and
  one builder pass every 5 minutes while the capture records.
- **Not changed:** uploads with no bridge target, a target from another device, a target that is not a live batch
  capture, and copies already claimed by a conversation.
