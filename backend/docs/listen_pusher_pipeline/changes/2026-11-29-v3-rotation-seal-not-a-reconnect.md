# 2026-11-29: a rotation seal never takes the v3 reconnect hold

## What changed

`database/conversations_v3.py` `_live_cut` no longer counts a recording that listen rotation sealed (a valid
`v3_rotation_cap_seconds`, read through `_rotation_cap`) as a seal that cut live speech. Rotation's own hold
(`policy.awaiting_transcript`) alone decides such a recording, under either `CONVERSATIONS_V3_CAPTURE_CONTINUITY`
setting. The other recordings in the same load are still checked for reconnect cuts. Contract:
[Recording-derived conversations v3](../../listen_pusher_pipeline.mdx#recording-derived-conversations-v3).
This follows [the reconnect hold](2026-11-29-v3-reconnect-successor-hold.md).

## Why

Rotation seals a recording at its cap, often mid-speech, and opens the next one on the same device at once, so
the reconnect rule matched it too. When the next recording entered the server-batch handoff (`completed` with
`home_transcription_pending_at`) before its transcript landed, rotation's hold let the stretch go, and the reconnect
hold then kept it open for up to 15 minutes after that close.

Synthetic case: the first recording rotates at 300 s, and the next one closes into the handoff at 400 s. With
capture continuity on, the first card's notes could wait until about 1,300 s. They are now queued at 621 s, as
with continuity off and before the reconnect hold.

## Latency and cost

- **Rotation-sealed recordings:** the same as before the reconnect hold. Rotation is off by default
  (`CONVERSATIONS_V3_RECORDING_ROTATION`).
- **Reconnect cuts:** unchanged.
- **Reads:** a rotation seal no longer opens a reconnect window query.
