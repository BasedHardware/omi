# End checkpoint: an End waits for its own audio (2026-11-30)

## Problem

Ending a conversation (pendant double-tap, End, Finish, record stop) finalized at once with whatever
the server had already transcribed. Speech from the last seconds before the End was still in
flight: in the pendant's send queue (up to ~2 s under congestion), in the phone's open batch file
(60 s cap, then an upload hold of 60 s foreground / 300 s background), or inside streaming STT
(final words lag ~1-2 s; the local Parakeet harness answers only after a pause). The first
transcript and summary missed the tail; offline sync merged it minutes later, and on v3 the
summary was redone only past a 100-word / 10 % threshold, so a short tail could stay out of it.

## Contract

One End = one `end_id` (UUIDv4, minted by the app). The End is a barrier in the audio, not a time:
finalization waits (bounded) until the audio up to the barrier is transcribed into the ended
conversation.

### 1. Pendant -> app (button characteristic `23BA7925-...`)

The double-tap notify grows from 8 to 12 bytes; older apps read only bytes 0-3.

| bytes | type | value |
|---|---|---|
| 0-3 | int32 LE | `2` (double tap), unchanged |
| 4-7 | int32 LE | `0`, unchanged |
| 8-11 | uint32 LE | end marker: `0x00010000 \| end_packet_index`, or `0` when no audio is streaming |

`end_packet_index` is the 16-bit transport packet index (audio notify header bytes 0-1) of the last
Opus frame holding audio captured at or before the moment the double tap was recognized. The
notify is retried (up to 3 times over ~300 ms) when the stack refuses it. An 8-byte payload (old
firmware) means "no marker".

### 2. App: where the End sits in the audio

- With a marker: the phone waits (at most 1.5 s, wrap-aware 16-bit compare) until it has received
  the audio packet `end_packet_index`; that packet is the last one before the End.
- Without one: the last packet received when the tap arrived, plus 300 ms of audio.
- The same barrier applies to the End button, Finish and record stop (no marker: the moment of the
  tap).

### 3. App -> server, live lane (`/v4/listen` text frame)

```json
{"type": "end_checkpoint", "version": 1, "end_id": "<uuid>", "ended_at": 1796084377.123,
 "capture_root": "<root or null>", "source_frame": 12345, "barrier": "pendant_marker"}
```

Sent immediately after the last audio frame before the End, in socket order. Frames sent after it
belong to whatever comes next. `capture_root` / `source_frame` repeat the last frame's
`capture_evidence_frame` position when the app has one (else null).

Server: everything received before this frame is the ended conversation's audio. The listen session
forces STT to finalize pending audio (Soniox `{"type":"finalize"}`; Parakeet harness: mid-stream
`flush`), commits final words whose audio ends at or before the barrier to the ending conversation
(words after it go to the next one), then records the checkpoint as drained in Redis
`end_checkpoint:{uid}:{end_id}` (`through_s`, `segments`, `status`; TTL 10 min) and answers on the
socket:

```json
{"type": "end_checkpoint_ack", "end_id": "<uuid>", "status": "drained"}
```

`status` is `drained` or `timeout` (drain bounded at 4 s). Unknown to an old server: ignored.

### 4. App -> server, batch lane

When the phone holds pendant audio in batch files instead of streaming it, it seals the open file at
the barrier and uploads it at once (no upload hold), sending `end_id` as the query parameter
`end_id` on `POST /v2/sync-local-files`. The server runs that job in the fresh lane and marks the
same Redis checkpoint drained when its transcript is committed.

### 5. App -> server, HTTP End (`POST /v1/conversations`)

New headers, sent with every End when the app's `end_checkpoint` experiment is on:

- `X-Omi-End-Id: <uuid>`
- `X-Omi-End-Lane: live | batch | pending | none`
- `X-Omi-End-Barrier: pendant_marker | estimate | immediate` (diagnostic: how the app chose the closing packet)
- `X-Omi-Ended-At` (existing) is always sent with them.

Server: `live` waits up to 5 s for the checkpoint, `batch` up to 30 s, then finalizes. `pending` finalizes without a receipt wait and retains the cut for late-tail repair.
`none` (no audio pending) or no header: today's behaviour. On timeout it finalizes anyway, logs it and marks
the conversation `end_tail_pending: true`. The response shape is unchanged.

`barrier` (socket frame and `X-Omi-End-Barrier`) is diagnostic only: `pendant_marker` (the firmware
named the packet), `estimate` (last received + 300 ms), `immediate` (no pendant audio). The server logs
it as a closed set (`event=end_checkpoint`, `event=end_checkpoint_request`) and never branches on it.

### 6. Late tail

Audio that starts before the conversation's End and is merged after finalization (any lane) always
re-runs the summary (v3 and legacy), regardless of the 100-word / 10 % threshold, debounced ~10 s. Only words the conversation did not
already hold count: the phone's safety copies of speech the live socket already delivered are
re-transcribed and merged with slightly different wording, and that repeat is not a tail.

### 7. Observability

`event=end_checkpoint` with `lane`, `outcome` (`drained|timeout|missing`), `wait_ms`, `through_s`;
`event=end_finalize_completeness` with the share of pre-End audio transcribed at finalize.
A drained provider or batch commit proves a share of 1. A timeout or missing receipt reports
`unknown` when no complete audio denominator and aligned commit watermark are available.
An unsupported provider returns `timeout`. The app can issue HTTP End immediately after sending the
ordered socket frame and does not need to wait for its ack.

## Rollout

- App: behind reliability experiment `end_checkpoint` (on in debug / `local_dev` builds).
- Server: active only when the app sends the header or socket frame. Kill switch:
  `END_CHECKPOINT_ENABLED=false`.
- Firmware: additive; older apps ignore the extra bytes.
