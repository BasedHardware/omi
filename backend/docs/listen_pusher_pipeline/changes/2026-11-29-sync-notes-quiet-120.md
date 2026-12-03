# 2026-11-29: prod notes wait 120 s, not 600 s, after the last synced audio

## What changed

`SYNC_PROCESSING_QUIET_SECONDS` is set to `120` on the four prod backend Cloud Run services (`backend`,
`backend-sync`, `backend-sync-backfill`, `backend-integration`; the projection pump inherits it from integration).
No code change: 120 is the floor `utils.sync.processing_hold.quiet_seconds` already clamps to. Contract:
[Sync full-processing settle window](../../listen_pusher_pipeline.mdx#sync-full-processing-settle-window-occasion-architecture-step-1).

`SYNC_REPROCESS_SETTLE_SECONDS` stays 600, so a re-run after late audio is still coalesced over ten minutes. The
120 s applies where hold admission decides the wait: the first summary, claimed at its 120 s deadline.

## Why

Prod, 2026-11-28 15:35 to 18:35 ET, 3,790 Home-visible pendant conversations: 15% sat in the quiet wait, with a
median of 17.1 min from end of speech to first summary. Simulated at 120 s that group's median is 9.1 min and the
overall median moves from 10.5 to 8.5 min. Of content arrivals that follow another within ten minutes, 96% follow
within 120 s (`omi_sync_content_arrival_gap_seconds`, 24 h).

## Cost and rollback

Arrivals 120 to 600 s after the previous one were about 27.7k a day. Each can cost one more full processing run
(about $0.004), so the ceiling is about $110 a day; immaterial appends and the one automatic late run per
conversation keep the real figure below it. Watch `omi_sync_processing_hold_total{outcome="late_cap"}` and the
`ready` rate. Rollback: remove the four overlay entries (default 600).
